"""A small, rule-based (keyword-matched) assistant -- deliberately not an
LLM call, per the same transparent-over-fancy spirit as the rest of this
codebase's ML. It only ever answers from data already computed elsewhere
(compute_food_planning, build_order_analytics, build_campus_overview, plain
counts) and never mutates anything: a request that would change real data
(schedule a promotion, place an order) comes back as a link to the existing
guarded form, not something the bot quietly does on your behalf.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from models import MenuItem, Merchant, Order, OrderItem, Promotion, RefundRequest, User

# Same heuristic as the frontend's beverage detection (menu-customizations.ts)
# -- a category tag if the merchant set one, else a name/description match.
BEVERAGE_PATTERN = re.compile(
    r"\b(coffee|latte|cappuccino|tea|teh|kopi|cocoa|chocolate milk|milo|juice|"
    r"smoothie|drink|beverage|soda|milkshake|milk tea)\b",
    re.IGNORECASE,
)
CATEGORY_PATTERN = re.compile(r"Category:\s*([^|\]]+)", re.IGNORECASE)


def _is_beverage(item: MenuItem) -> bool:
    category_match = CATEGORY_PATTERN.search(item.description or "")
    if category_match and "beverage" in category_match.group(1).lower():
        return True
    return bool(BEVERAGE_PATTERN.search(f"{item.name} {item.description or ''}"))


FAQ = {
    "pickup": "Orders are picked up at the time slot you chose at checkout. Show up around then. The stall marks your order ready; there's no separate queue number.",
    "payment": "Checkout goes through DuitNow. You confirm the amount and pay from your bank app or e-wallet; the order shows as confirmed once that's verified.",
    "refund": "If a merchant has to reject a paid order, a refund request opens on your account automatically. It's reviewed and audited manually, never silently auto-approved.",
}

MENUS = {
    "customer": "Ask me things like \"what's popular\", \"what's cheap\", \"anything halal/vegetarian\", \"any deals right now\", \"where's my order\", or \"how does pickup/payment/refund work\".",
    "merchant": "Ask me things like \"how are my sales today\", \"what should I prepare\", \"any sold out items\", or \"how do I create a promotion\".",
    "admin": "Ask me things like \"campus demand\", \"platform sales today\", or \"any refunds waiting on me\".",
    "guest": "Sign in to ask about your own orders. I can still tell you what's popular, what's cheap, or how pickup/payment/refunds work.",
}

# Tappable follow-ups shown with the greeting/fallback reply -- lets someone
# who just typed "hi" (or "hola", or anything else that matched no rule
# above, in any language) continue with a tap instead of having to think of
# a question to type.
SUGGESTIONS = {
    "customer": ["What's popular?", "What's cheap?", "Any deals right now?", "How does pickup work?"],
    "merchant": ["How are my sales today?", "What should I prepare?", "Any sold out items?", "How do I create a promotion?"],
    "admin": ["Campus demand?", "Platform sales today?", "Any refunds waiting on me?"],
    "guest": ["What's popular?", "What's cheap?", "Any deals right now?", "How does pickup work?"],
}

THANKS_PATTERN = re.compile(r"\b(thanks|thank you|thx|cheers|appreciate it)\b", re.IGNORECASE)
WHOAMI_PATTERN = re.compile(r"\b(my name|who am i)\b", re.IGNORECASE)
DIETARY_WORDS = ["halal", "vegetarian", "vegan", "gluten-free", "gluten free"]

BUDGET_PATTERN = re.compile(r"\b(?:under|below|less than|up to|at most|budget(?: of)?)\s*(?:rm\s*)?\d+(?:\.\d{1,2})?\b|\brm\s*\d+(?:\.\d{1,2})?\b")


def _followup_query(message: str, previous_query: Optional[str]) -> str:
    """Carry only search text, never identity, permissions or database results."""
    if not previous_query or not re.match(r"^(?:and\b|also\b|what about\b|how about\b|only\b|instead\b)", message):
        return message
    previous = previous_query.lower()[:300]
    if BUDGET_PATTERN.search(message):
        previous = BUDGET_PATTERN.sub("", previous)
    if re.search(r"\b(vegetarian|vegan|halal|gluten[ -]?free)\b", message) and "instead" in message:
        previous = re.sub(r"\b(vegetarian|vegan|halal|gluten[ -]?free)\b", "", previous)
    return (previous + " " + re.sub(r"^(?:and|also|what about|how about|only|instead)\s*", "", message))[:300]


def _campus_help(message: str) -> Optional[dict]:
    topics = [
        (r"\b(allerg\w*|peanut|nut.free)\b", "I can't verify allergen safety from menu labels. Contact the merchant about ingredients and cross-contact before ordering; a vegetarian or halal label does not establish allergen safety.", "/messages", "Contact a merchant"),
        (r"\b(back.to.back|in a hurry|short break|late for class|only .*minutes)\b", "For a short break, check an available pickup slot before ordering and wait for the merchant's ready status before collecting. I can't guarantee preparation time or that you'll make your next class. If timing is tight, confirm with the stall first.", "/", "Check menus and pickup options"),
        (r"\b(budget tracker|track.*spend|spending|spent)\b", "The budget tracker helps you review spending recorded through this platform. It doesn't know about purchases made elsewhere. You can also ask me for meals under a specific amount, such as RM8.", "/profile#spending-tracker", "Open spending tracker"),
        (r"\b(contact|support|human|report a problem|complaint)\b", "For help with an order, open your orders and message the stall. For a platform issue, open Messages and choose Contact Payvolution support. Don't share passwords or verification codes.", "/messages", "Open Messages"),
        (r"\b(how (?:do i|can i|to) (?:place an? order|order|pre.order)|help (?:me|us)(?: to)? (?:order|buy|place an? order)|(?:can|could|would) you (?:order|buy)|(?:i want|i would like|i need) to (?:order food|place an? order)|first time|how.*website work)\b", "I can guide you through ordering. Open a stall, choose a dish and tap Customise to add it to your cart. Open Cart, choose an available pickup slot and follow checkout. Pay using the merchant's QR instructions and upload your receipt for verification. Check order updates and collect when the stall marks it ready.", "/", "Browse menus"),
    ]
    for pattern, reply, href, label in topics:
        if re.search(pattern, message):
            return {"reply": reply, "action": {"type": "link", "href": href, "label": label}}
    return None


def _greeting(role: str) -> dict:
    return {"reply": "Hey there! Tap a phrase below to get started.", "action": None,
            "suggestions": SUGGESTIONS.get(role, SUGGESTIONS["guest"])}


def _thanks() -> dict:
    return {"reply": "You're welcome! Ask away if anything else comes up.", "action": None}


def _faq(key: str) -> dict:
    return {"reply": FAQ[key], "action": None}


def _menu_filters(message: str) -> tuple[Optional[float], bool, list[str]]:
    """Extract explicit constraints before broad recommendation keywords."""
    match = re.search(r"\b(under|below|less than|up to|at most|budget(?: of)?)\s*(?:rm\s*)?(\d+(?:\.\d{1,2})?)\b", message)
    budget = float(match[2]) if match else None
    inclusive = bool(match and match[1] in ("up to", "at most", "budget", "budget of"))
    if budget is None:
        match = re.search(r"\brm\s*(\d+(?:\.\d{1,2})?)\b", message)
        if match:
            budget, inclusive = float(match[1]), True
    dietary = [word for word in ("halal", "vegetarian", "vegan", "gluten-free")
               if re.search(r"\b" + word.replace("-", "[ -]?") + r"\b", message)]
    return budget, inclusive, dietary


async def _customer_search(db: AsyncSession, message: str, plan=None) -> dict:
    from assistant_search import COPY
    if plan and plan.campus_scope != 'any':
        return {'reply': COPY[plan.language][2], 'action': None}
    budget, inclusive, dietary = _menu_filters(message)
    spice = None
    search_text = message
    if re.search(r"\b(?:non[ -]?spicy|not spicy|tak pedas|tidak pedas)\b", message):
        spice = False
        search_text = re.sub(r"\b(?:non[ -]?spicy|not spicy|tak pedas|tidak pedas)\b", "", message)
    elif re.search(r"\b(spicy|pedas)\b", message):
        spice = True
        search_text = re.sub(r"\b(spicy|pedas)\b", "", message)
    if budget is None and re.search(r"\b(cheap|affordable|budget|value)\b", message):
        budget = 10
    # Match actual menu words, rather than guessing dishes or dietary suitability.
    stop = set("i im i'm am want need looking for find show me some a an as the any have do you can could please recommend food meal meals something to eat under below less than up at most budget of rm cheap affordable value halal vegetarian vegan gluten free and or with options dishes thanks thank what about how only also instead today now right available lah leh ah bro hungry ringgit got anything lunch dinner breakfast hey hi hello".split())
    ranking_words = {"cheapest", "expensive", "highest", "lowest", "priced", "price", "cost", "costliest", "which", "s"}
    stop.update(('are', 'here', 'foods', 'makanan', 'ada', 'apa'))
    terms = [word for word in re.findall(r"[a-z]+", search_text)
             if word not in stop and word not in ("what", "whats", "is", "there", "get", "buy")]
    terms = [word for word in terms if word not in ranking_words]
    expensive = bool(re.search(r"\b(expensive|costliest|highest)\b", message))
    ranking = expensive or bool(re.search(r"\b(cheapest|lowest)\b", message))
    if plan:
        budget, inclusive, dietary = plan.budget, plan.inclusive, plan.dietary
        spice = None if plan.spice is None else plan.spice == 'spicy'
        terms = [term.strip().lower() for term in plan.terms]
        expensive, ranking = plan.sort == 'price_desc', True
    if re.search(r"\b(without|except|exclude|no|not)\b", search_text):
        return {"reply": "I can't reliably apply ingredient exclusions yet. Please check ingredients with the merchant. For dietary searches, you can ask for merchant-tagged vegan, vegetarian, halal or gluten-free options.", "action": None}
    if "or" in message.split():
        return {"reply": "Please search one alternative at a time, such as 'find chicken under RM10', then 'find rice under RM10'. I combine requirements in a single search.", "action": None}
    query = (
        select(MenuItem, Merchant.name).join(Merchant, Merchant.id == MenuItem.merchant_id)
        .where(MenuItem.is_available == True, Merchant.is_active == True,
               Merchant.is_deleted.is_(False), Merchant.is_preview.is_not(True),
               MenuItem.approval_status == 'approved')
    )
    if plan and plan.location:
        query = query.where(func.lower(Merchant.location).contains(plan.location.lower(), autoescape=True))
    if plan and plan.merchant:
        query = query.where(Merchant.name == plan.merchant)
    rows = (await db.execute(query)).all()
    matches = []
    for item, merchant in rows:
        if spice is not None:
            tag = re.search(r"Spiciness:\s*([^|\]\n]+)", item.description or "", re.I)
            label = tag[1].strip().lower() if tag else ''
            non_spicy = label in ('non-spicy', 'non spicy', 'not spicy')
            is_spicy = label in ('mild', 'medium', 'hot', 'extra hot', 'spicy', 'very spicy', 'mildly spicy', 'mild spicy', 'medium spicy', 'extra spicy')
            if _is_beverage(item) or not (is_spicy if spice else non_spicy):
                continue
        price = float(item.price)
        if budget is not None and (price > budget if inclusive else price >= budget):
            continue
        tag = re.search(r"(?:\[|\|)\s*Dietary:\s*([^|\]]+)", item.description or "", re.IGNORECASE)
        labels = {x.strip().lower().replace(" ", "-") for x in tag[1].split(",")} if tag else set()
        if any(word not in labels for word in dietary):
            continue
        searchable = f"{item.name} {merchant} {item.description or ''}".lower()
        if terms and not all(re.search(r"\b" + re.escape(term) + r"\b", searchable) for term in terms):
            continue
        if not terms and (budget is not None or ranking) and _is_beverage(item):
            continue
        matches.append((price, item.name, merchant))
    if not matches:
        if plan:
            return {'reply': COPY[plan.language][1], 'action': None}
        return {"reply": "I couldn't find an available menu item matching all those requirements. Try a different dish, a higher budget, or browse the menus. Dietary searches use merchant labels only.",
                "action": {"type": "link", "href": "/", "label": "Browse menus"},
                "search_context": message, "suggestions": ["What about up to RM15?", "How does pickup work?"]}
    ordered = sorted(matches, key=lambda row: (-row[0] if expensive else row[0], row[1], row[2]))
    listed = "\n".join(f"• {name} — RM{price:.2f} ({merchant})" for price, name, merchant in ordered[:5])
    note = "\nDietary labels are supplied by merchants; confirm ingredients and allergens with the stall." if dietary else ""
    direction = "highest" if expensive else "lowest"
    if plan:
        from assistant_context import encode_context
        return {'reply': COPY[plan.language][0] + '\n' + listed,
                'action': None, 'search_context': encode_context('merchant', plan.merchant) if plan.merchant else plan.query_text()}
    return {"reply": f"Available menu matches, {direction} listed price first (before discounts or add-ons):\n{listed}{note}",
            "action": {"type": "link", "href": "/", "label": "Browse menus"},
            "search_context": message, "suggestions": ["Only vegetarian", "What about under RM8?", "How does pickup work?"]}


async def _personal_totals(db: AsyncSession, user: Optional[User], spending: bool) -> dict:
    if not user or user.role != "customer":
        return {"reply": "Sign in as a customer to view your own spending and order totals.",
                "action": {"type": "link", "href": "/login", "label": "Sign in"}}
    from customer_analytics import MYT, PAID
    now = datetime.now(timezone.utc)
    query = select(func.count(Order.id)).where(Order.customer_id == user.id, Order.created_at <= now)
    if spending:
        start = now.astimezone(MYT).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        query = select(func.coalesce(func.sum(Order.total_price), 0)).where(
            Order.customer_id == user.id, Order.status.in_(PAID),
            Order.created_at >= start, Order.created_at <= now)
        amount = (await db.execute(query)).scalar_one()
        reply = (f"Your confirmed order spending for {start.strftime('%B %Y')} so far is RM{amount:.2f} "
                 "(Malaysia time, based on order creation date). This counts preparing, ready and completed orders; "
                 "pending, cancelled and rejected orders are excluded. This is platform order spending, not a bank balance or net refund statement.")
    else:
        count = (await db.execute(query)).scalar_one()
        reply = f"You have placed {count} orders in total on this account, including pending, cancelled and rejected orders. This counts orders, not individual dishes."
    return {"reply": reply, "action": {"type": "link", "href": "/profile#spending-tracker" if spending else "/orders", "label": "View spending" if spending else "View orders"}}


async def _customer_popular(db: AsyncSession) -> dict:
    quantity = func.sum(OrderItem.quantity)
    rows = (await db.execute(
        select(MenuItem.name, Merchant.name, quantity.label("q"))
        .join(OrderItem, OrderItem.menu_item_id == MenuItem.id)
        .join(Order, Order.id == OrderItem.order_id)
        .join(Merchant, Merchant.id == MenuItem.merchant_id)
        .where(Order.status == "completed",
               Order.created_at >= datetime.now(timezone.utc) - timedelta(days=30),
               MenuItem.is_available == True, Merchant.is_active == True)
        .group_by(MenuItem.id, MenuItem.name, Merchant.name)
        .order_by(quantity.desc()).limit(5)
    )).all()
    if not rows:
        return {"reply": "Not enough recent orders yet to say what's popular.", "action": None}
    listed = "; ".join(f"{name} ({merchant})" for name, merchant, _ in rows)
    return {"reply": f"Most ordered in the last 30 days: {listed}.",
            "action": {"type": "link", "href": "/", "label": "Browse Campus Favourites"}}


async def _customer_value(db: AsyncSession) -> dict:
    items = (await db.execute(
        select(MenuItem).join(Merchant, Merchant.id == MenuItem.merchant_id)
        .where(MenuItem.is_available == True, MenuItem.price < 10, Merchant.is_active == True)
    )).scalars().all()
    food_items = sorted((item for item in items if not _is_beverage(item)), key=lambda item: item.price)
    if not food_items:
        return {"reply": "Nothing under RM10 right now (drinks don't count towards this).", "action": None}
    listed = "; ".join(f"{item.name} (RM{float(item.price):.2f})" for item in food_items[:5])
    return {"reply": f"Under RM10 right now, drinks excluded: {listed}.",
            "action": {"type": "link", "href": "/", "label": "Browse Under RM10"}}


async def _customer_deals(db: AsyncSession) -> dict:
    now = datetime.now(timezone.utc)
    rows = (await db.execute(
        select(Promotion.name, MenuItem.name, Merchant.name)
        .join(MenuItem, MenuItem.id == Promotion.menu_item_id)
        .join(Merchant, Merchant.id == Promotion.merchant_id)
        .where(Promotion.starts_at <= now, Promotion.ends_at > now, Promotion.stopped_at.is_(None))
    )).all()
    if not rows:
        return {"reply": "No active promotions right now. Check back later.", "action": None}
    listed = "; ".join(f"{promo} on {item} ({merchant})" for promo, item, merchant in rows[:5])
    return {"reply": f"Active deals: {listed}.", "action": {"type": "link", "href": "/", "label": "Browse Deals & Discounts"}}


async def _customer_dietary(db: AsyncSession, message: str) -> dict:
    # Reuses the merchant's own "[Dietary: Halal, Vegetarian, ...]" description
    # tag -- same convention the menu-manager UI writes, so this never
    # fabricates a dietary claim the merchant didn't themselves enter.
    word = next((candidate for candidate in DIETARY_WORDS if candidate.replace("-", " ") in message.lower()
                or candidate.replace(" ", "-") in message.lower()), None)
    if word is None:
        return {"reply": "Which dietary need: halal, vegetarian, vegan, or gluten-free?", "action": None}
    label = "Gluten-Free" if "gluten" in word else word.capitalize()
    items = (await db.execute(
        select(MenuItem).join(Merchant, Merchant.id == MenuItem.merchant_id)
        .where(MenuItem.is_available == True, Merchant.is_active == True,
               MenuItem.description.ilike(f"%Dietary:%{label}%"))
    )).scalars().all()
    if not items:
        return {"reply": f"No dishes are currently tagged {label}. That just means no merchant has marked one yet, not that none qualify.", "action": None}
    listed = "; ".join(item.name for item in items[:5])
    return {"reply": f"Tagged {label}: {listed}.", "action": {"type": "link", "href": "/", "label": "Browse the menu"}}


async def _customer_order_status(db: AsyncSession, user: Optional[User]) -> dict:
    if not user or user.role != "customer":
        return {"reply": "Sign in as a customer first so I can look up your order.",
                "action": {"type": "link", "href": "/login", "label": "Sign in"}}
    row = (await db.execute(
        select(Order, Merchant.name).join(Merchant, Merchant.id == Order.merchant_id)
        .where(Order.customer_id == user.id).order_by(Order.created_at.desc()).limit(1)
    )).first()
    if not row:
        return {"reply": "You don't have any orders yet.", "action": None}
    order, merchant_name = row
    return {"reply": f"Your most recent order from {merchant_name} is currently '{order.status.replace('_', ' ')}'.",
            "action": {"type": "link", "href": "/orders", "label": "View my orders"}}


async def _merchant_profile(db: AsyncSession, user: User) -> Optional[Merchant]:
    result = await db.execute(select(Merchant).where(Merchant.user_id == user.id, Merchant.is_deleted.is_(False)))
    return result.scalars().first()


async def _merchant_sales(db: AsyncSession, merchant: Merchant) -> dict:
    from main import build_order_analytics
    summary = (await build_order_analytics(db, 1, merchant_id=merchant.id))["summary"]
    return {"reply": f"Today so far: RM{summary['total_revenue']:.2f} confirmed sales across "
                     f"{summary['confirmed_orders']} confirmed orders ({summary['active_orders']} active now).",
            "action": {"type": "link", "href": "/vendor/analytics", "label": "Open Store Analytics"}}


async def _merchant_prepare(db: AsyncSession, merchant: Merchant) -> dict:
    from main import compute_food_planning
    planning = await compute_food_planning(db, merchant)
    upcoming = sorted((row for row in planning["forecasts"] if row["expected"] is not None),
                      key=lambda row: (row["date"], -row["expected"]))
    if not upcoming:
        return {"reply": "Not enough history yet to forecast your upcoming pickup days. Log a few daily food records first.",
                "action": {"type": "link", "href": "/vendor/dashboard", "label": "Open Food Planning"}}
    next_date = upcoming[0]["date"]
    top_for_day = [row for row in upcoming if row["date"] == next_date][:3]
    listed = " ".join(row["story"] for row in top_for_day)
    return {"reply": listed, "action": {"type": "link", "href": "/vendor/dashboard", "label": "Open Food Planning"}}


async def _merchant_sold_out(db: AsyncSession, merchant: Merchant) -> dict:
    rows = (await db.execute(select(MenuItem.name).where(
        MenuItem.merchant_id == merchant.id, MenuItem.is_available == False))).scalars().all()
    if not rows:
        return {"reply": "Nothing marked sold out right now.", "action": None}
    return {"reply": f"Currently marked sold out: {', '.join(rows)}.",
            "action": {"type": "link", "href": "/vendor/menu", "label": "Open Menu"}}


def _merchant_promotion_help() -> dict:
    return {"reply": "Create one under Menu -> Deals & Discounts: pick a dish, a % or RM discount, and a "
                     "start/end time. I won't schedule one for you from chat because it changes real prices for "
                     "real customers, so it needs your own confirmation on that form.",
            "action": {"type": "link", "href": "/vendor/menu", "label": "Open Deals & Discounts"}}


async def _admin_campus_demand(db: AsyncSession) -> dict:
    from main import build_campus_overview
    overview = await build_campus_overview(db)
    if not overview["demand_by_day"]:
        return {"reply": "Not enough history yet for a campus-wide forecast.",
                "action": {"type": "link", "href": "/admin/analytics", "label": "Open Platform Analytics"}}
    top_day = overview["demand_by_day"][0]
    trend_bits = []
    if overview["trending_up"]:
        row = overview["trending_up"][0]
        trend_bits.append(f"rising: {row['menu_item_name']} ({row['merchant_name']})")
    if overview["trending_down"]:
        row = overview["trending_down"][0]
        trend_bits.append(f"falling: {row['menu_item_name']} ({row['merchant_name']})")
    trend_text = f" Notable trend: {'; '.join(trend_bits)}." if trend_bits else ""
    return {"reply": f"Across {overview['merchants_included']} active stalls, expect about "
                     f"{round(top_day['expected_portions'])} orders on {top_day['date']}.{trend_text}",
            "action": {"type": "link", "href": "/admin/analytics", "label": "Open Platform Analytics"}}


async def _admin_platform_sales(db: AsyncSession) -> dict:
    from main import build_order_analytics
    summary = (await build_order_analytics(db, 1))["summary"]
    return {"reply": f"Platform today so far: RM{summary['total_revenue']:.2f} confirmed sales, "
                     f"{summary['total_orders']} orders, {summary['customers']} customers.",
            "action": {"type": "link", "href": "/admin/analytics", "label": "Open Platform Analytics"}}


async def _admin_refunds(db: AsyncSession) -> dict:
    # "verified" is the only closed refund status (see REFUND_STATUS_LABELS in
    # main.py); everything else still needs someone's attention.
    pending = (await db.execute(
        select(func.count()).select_from(RefundRequest).where(RefundRequest.status != "verified")
    )).scalar_one()
    if not pending:
        return {"reply": "No refund cases are waiting right now.", "action": {"type": "link", "href": "/admin/refunds", "label": "Open Refunds"}}
    return {"reply": f"{pending} refund case(s) still open (not yet verified/closed).",
            "action": {"type": "link", "href": "/admin/refunds", "label": "Open Refunds"}}


# Checked in order, first match wins -- a more specific rule (e.g. "track my
# order") is listed before a broader one, the same keyword-matching style
# already used for category/beverage detection elsewhere in this codebase.
# Deliberately no standalone "greeting" rule: a message like "hi, how are my
# sales today" should answer the real question, not stop at "hi". A bare
# greeting/help message naturally matches nothing below and falls through to
# the greeting reply at the end of answer() instead.
RULES: list[tuple[str, re.Pattern, str]] = [
    ("customer", re.compile(r"\b(track|status|where.*(my )?order|order.*(ready|confirmed|arrived|prepared))\b", re.IGNORECASE), "order_status"),
    ("customer", re.compile(r"\b(popular|trending|best seller|top dish|favou?rite|most ordered|recommend)\b", re.IGNORECASE), "popular"),
    ("customer", re.compile(r"\b(cheap|value|budget|affordable|under\s*10|less than\s*10|afford)\b", re.IGNORECASE), "value"),
    ("customer", re.compile(r"\b(deal|discount|promo|offer)s?\b", re.IGNORECASE), "deals"),
    ("customer", re.compile(r"\b(halal|vegetarian|vegan|gluten[\s-]?free)\b", re.IGNORECASE), "dietary"),
    ("customer", re.compile(r"\b(pick\s?up|collect(?:ion)?|collection slot)\b", re.IGNORECASE), "faq_pickup"),
    ("customer", re.compile(r"\bpay(ment)?\b", re.IGNORECASE), "faq_payment"),
    ("customer", re.compile(r"\brefund\b", re.IGNORECASE), "faq_refund"),
    ("merchant", re.compile(r"\b(sales|revenue|how.{0,4}(am|'m) i doing|earning|how much.*(earn|earned|made))\b", re.IGNORECASE), "merchant_sales"),
    ("merchant", re.compile(r"\b(prepare|forecast|demand|how many portions|how much.*(cook|make))\b", re.IGNORECASE), "merchant_prepare"),
    ("merchant", re.compile(r"\b(sold\s?out|out of stock|unavailable)\b", re.IGNORECASE), "merchant_sold_out"),
    ("merchant", re.compile(r"\b(promotion|discount|deal)s?\b", re.IGNORECASE), "merchant_promotion"),
    ("admin", re.compile(r"\b(campus|demand|forecast|how busy|expected orders)\b", re.IGNORECASE), "admin_demand"),
    ("admin", re.compile(r"\brefunds?\b", re.IGNORECASE), "admin_refunds"),
    ("admin", re.compile(r"\b(sales|revenue|platform|today'?s numbers)\b", re.IGNORECASE), "admin_sales"),
]


async def answer(db: AsyncSession, user: Optional[User], message: str, previous_query: Optional[str] = None) -> dict:
    role = user.role if user and user.role in ("customer", "merchant", "admin") else "guest"
    # A guest still gets the customer-flavoured rules (popular/value/deals/FAQ);
    # only the sign-in-required ones (order status) check the role themselves.
    effective_role = role if role != "guest" else "customer"

    message = message.lower().replace("’", "'").strip()
    from assistant_knowledge import site_answer, KnowledgeLookup, lookup
    published_answer = site_answer(message)
    if published_answer:
        return published_answer
    # Check explicit outside-topic requests before broad keywords such as
    # "popular", "budget", "support" and "forecast" can route them elsewhere.
    if re.search(r"\b(latest news|world news|politic\w*|election\w*|president|prime minister|"
                 r"strait of hormuz|palestine|iran war|write my (?:assignment|essay|homework)|"
                 r"lottery numbers|horoscope)\b", message):
        return _outside_topic()
    # Normalize everyday price wording before intent detection and dish matching.
    message = re.sub(r"\b(cheaper|inexpensive|low[ -]cost|budget[ -]friendly|pocket[ -]friendly)\b", "cheap", message)
    message = re.sub(r"\b(lowest|lower)\s+price\b", "cheapest", message)

    if re.search(r"\b(spend|spent|spending)\b", message) and re.search(r"\bthis month\b", message):
        return await _personal_totals(db, user, spending=True)
    if re.search(r"\borders?\b", message) and re.search(r"\b(how many|total|number of)\b", message) and re.search(r"\b(my|i|me)\b", message):
        if re.search(r"\b(today|month|week|year|completed)\b", message):
            return {"reply": "I can currently count all orders placed on your account across all time. Ask 'how many orders have I made?' or open your orders to review a specific period or status.", "action": {"type": "link", "href": "/orders", "label": "View orders"}}
        return await _personal_totals(db, user, spending=False)
    wants_person = re.search(
        r"\b(?:speak|talk|chat|connect|contact|reach|message|get|need|want)\b.{0,45}"
        r"\b(?:admin|administrator|support|team|someone|somebody|person|agent|staff)\b",
        message,
    )
    if wants_person or re.search(r"\b(human|real person|admin help|contact support|complaint|report a problem|not helpful|doesn't help|didn't help)\b", message):
        return {"reply": "This needs support from the team.", "action": None, "needs_support": True}
    if re.search(r"\b(charged|paid|deducted)\s+(?:me\s+)?(?:twice|two times)|\bduplicate (?:charge|payment)\b", message):
        return {"reply": "A possible duplicate payment needs review. Keep your payment receipt and avoid paying again while it is checked.",
                "action": None, "needs_support": True}
    help_reply = _campus_help(message)
    if help_reply:
        return help_reply
    if re.fullmatch(r"(?:thanks|thank you|thx|cheers|appreciate it)[!. ]*", message):
        return _thanks()

    # Handled directly from `user`, not the effective_role fallback used
    # below -- this is the one place a guest genuinely gets a different
    # answer than a signed-in customer (there's nothing to personalize for
    # a guest), so it doubles as a quick way to see whether a sign-in is
    # actually being recognized server-side.
    if WHOAMI_PATTERN.search(message):
        if user:
            return {"reply": f"You're signed in as {user.name}.", "action": None}
        return {"reply": "You're not signed in right now.", "action": {"type": "link", "href": "/login", "label": "Sign in"}}

    from assistant_llm import infer_intent
    from assistant_search import MenuSearch
    from assistant_context import decode_context, is_reference
    context = decode_context(previous_query)
    referring = context is not None and is_reference(message)
    if referring and re.search(r'\b(hours|open|close|location|where)\b|几点|幾點|营业|營業|哪里|哪裡|\b(buka|tutup|lokasi)\b', message):
        target = context['target'] if context['topic'] == 'merchant' else context['merchant']
        if target:
            return await lookup(db, KnowledgeLookup(intent='knowledge_lookup', topic='merchant', target=target))
    if referring and context['topic'] == 'dish' and re.search(r'\b(ingredients|contains|made of|price|cost|available)\b|成分|材料|多少钱|多少錢|还有|還有|\bbahan\b', message):
        return await lookup(db, KnowledgeLookup(intent='knowledge_lookup', topic='dish',
                            target=context['target'], merchant=context['merchant']))
    interpretation_text = message
    if referring:
        # Data only: no identity, authorization or instructions are stored here.
        import json
        interpretation_text = json.dumps({'question': message, 'public_catalogue_reference': context}, ensure_ascii=False)
    interpreted = await infer_intent(interpretation_text)
    if isinstance(interpreted, KnowledgeLookup):
        return await lookup(db, interpreted)
    if isinstance(interpreted, MenuSearch):
        if referring:
            interpreted.merchant = context['target'] if context['topic'] == 'merchant' else context['merchant']
        return await _customer_search(db, interpreted.query_text(), interpreted)
    if interpreted == 'out_of_scope':
        return _outside_topic()

    # Structured context must never be concatenated into a keyword search.
    legacy_query = None if context or (previous_query or '').lstrip().startswith('{') else previous_query
    search_message = _followup_query(message, legacy_query)
    if search_message != message:
        return await _customer_search(db, search_message)

    matched = next((intent for rule_role, pattern, intent in RULES
                    if rule_role == effective_role and pattern.search(message)), None)

    if matched is None:
        matched = next((intent for rule_role, pattern, intent in RULES
                        if rule_role == "customer" and pattern.search(message)), None)

    if matched not in ("order_status", "faq_pickup", "faq_payment", "faq_refund"):
        budget, _, dietary = _menu_filters(message)
        if budget is not None or dietary or matched == "value" or re.search(r"\b(spicy|pedas|find|looking for|i want|i need|do you have|show me|what is there as|hungry|cheapest|expensive|costliest|highest|lowest)\b", message):
            return await _customer_search(db, message)

    if matched is None:
        from assistant_intents import predict_intent
        from assistant_llm import infer_intent
        # Provider output selects existing handlers only; each handler retains
        # its ownership checks. Failure or disabled configuration stays local.
        inferred = interpreted or predict_intent(message)
        if inferred == "out_of_scope":
            return _outside_topic()
        if inferred == "support":
            return {"reply": "This needs support from the team.", "action": None, "needs_support": True}
        if inferred == "ordering_help":
            return _campus_help("how to order")
        matched = inferred

    if matched is None:
        if re.fullmatch(r"(?:hi|hello|hey|bello|help|hi there|hello there)[!. ]*", message):
            return _greeting(role)
        return {"reply": "I couldn't match that question yet. Try naming a dish and budget, such as 'find chicken under RM10', or choose a topic below. I can check menu data and explain ordering, but I can't place orders or change your account.",
                "action": None, "needs_support": True, "suggestions": SUGGESTIONS.get(role, SUGGESTIONS["guest"])}
    if matched == "order_status":
        return await _customer_order_status(db, user)
    if matched == "popular":
        return await _customer_popular(db)
    if matched == "value":
        return await _customer_value(db)
    if matched == "deals":
        return await _customer_deals(db)
    if matched == "dietary":
        return await _customer_dietary(db, message)
    if matched.startswith("faq_"):
        return _faq(matched[len("faq_"):])

    if matched in ("merchant_sales", "merchant_prepare", "merchant_sold_out", "merchant_promotion"):
        if not user or user.role != "merchant":
            return {"reply": "Sign in as a merchant to ask about your own sales, stock, or promotions.",
                    "action": {"type": "link", "href": "/vendor/login", "label": "Merchant sign in"}}
        merchant = await _merchant_profile(db, user)
        if not merchant:
            return {"reply": "No merchant profile found for this account.", "action": None}
        if matched == "merchant_sales":
            return await _merchant_sales(db, merchant)
        if matched == "merchant_prepare":
            return await _merchant_prepare(db, merchant)
        if matched == "merchant_sold_out":
            return await _merchant_sold_out(db, merchant)
        return _merchant_promotion_help()

    if matched in ("admin_demand", "admin_sales", "admin_refunds"):
        if not user or user.role != "admin":
            return {"reply": "Sign in as an admin to ask about platform-wide numbers.",
                    "action": {"type": "link", "href": "/admin/login", "label": "Admin sign in"}}
        if matched == "admin_demand":
            return await _admin_campus_demand(db)
        if matched == "admin_refunds":
            return await _admin_refunds(db)
        return await _admin_platform_sales(db)

    return _greeting(role)


def _outside_topic():
    return {"reply": "What would you like help with in Payvolution?", "action": None,
            "suggestions": SUGGESTIONS["customer"]}
