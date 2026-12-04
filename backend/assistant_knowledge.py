"""Published site facts and read-only public catalogue lookups."""
import re
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from models import Merchant, MenuItem
from assistant_context import encode_context


# Sources: frontend/src/app/about/page.tsx and components/SiteFooter.tsx.
STORY = ('Payvolution (Sunway Express Lane) is a campus food ordering and click-and-collect '
         'platform for the Sunway community. It was developed as a Diploma in Computer Science '
         'project at Sunway College to reduce waiting during short breaks between classes. '
         'Customers browse menus, order and choose pickup slots. Merchants manage menus and '
         'orders, and use sales and food-planning tools to understand demand. Orders are for pickup, not delivery.')
CREDITS = ('The website credits Aanandha James & Yang Wen Chin, and identifies the builders '
           'as the Payvolution Team, Sunway College, SDS.')


def site_answer(message):
    if re.search(r'who (?:made|built|created|developed) you', message, re.I):
        return {'reply': CREDITS, 'action': {'type': 'link', 'href': '/about', 'label': 'About Payvolution'}}
    if re.search(r'who are you|your name|你是谁|你是誰|siapa awak', message, re.I):
        return {'reply': "I'm the Payvolution assistant for Sunway Express Lane. I help with menus, stall information, ordering and pickup questions.", 'action': None}
    brand = re.search(r'payvolution|sunway express lane|this (?:website|platform|app)|这个平台|這個平台', message, re.I)
    if brand and re.search(r'founder|built|created|developed|builder|credit|创办|創辦|开发|開發|pengasas|pembangun', message, re.I):
        return {'reply': CREDITS, 'action': {'type': 'link', 'href': '/about', 'label': 'About Payvolution'}}
    if brand and re.search(r'what is|what.s|about|story|purpose|why|background|是什么|是什麼|故事|apa itu', message, re.I):
        return {'reply': STORY, 'action': {'type': 'link', 'href': '/about', 'label': 'Our story'}}
    return None


class KnowledgeLookup(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    intent: Literal['knowledge_lookup']
    topic: Literal['story', 'credits', 'identity', 'merchant', 'dish']
    target: str = Field(default='', max_length=120)
    merchant: str | None = Field(default=None, max_length=120)


async def lookup(db, plan):
    if plan.topic in ('story', 'credits', 'identity'):
        return {'reply': {'story': STORY, 'credits': CREDITS,
                         'identity': "I'm the Payvolution assistant for Sunway Express Lane."}[plan.topic],
                'action': {'type': 'link', 'href': '/about', 'label': 'About Payvolution'}}
    target = plan.target.strip()
    if not target:
        return {'reply': 'Which dish or stall would you like to know about?', 'action': None}
    public = (Merchant.is_active.is_(True), Merchant.is_deleted.is_(False), Merchant.is_preview.is_not(True))
    if plan.topic == 'merchant':
        query = select(Merchant.name, Merchant.description, Merchant.location, Merchant.pickup_schedule).where(
            *public, Merchant.name.icontains(target, autoescape=True)).limit(6)
        rows = (await db.execute(query)).all()
        if len(rows) != 1:
            return _choose(rows)
        name, bio, location, schedule = rows[0]
        parts = [name, f'Location: {location or "Not provided"}', f'Merchant description: {bio or "Not provided"}']
        if isinstance(schedule, dict):
            days = schedule.get('days') or []
            hours = []
            for day in days:
                if not isinstance(day, dict):
                    continue
                weekday = day.get('weekday')
                if isinstance(weekday, int) and 0 <= weekday <= 6:
                    hours.append(f'{("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")[weekday]} {day.get("opens", "?")}–{day.get("closes", "?")}')
            if hours:
                parts.append('Recorded weekly pickup hours (Malaysia time): ' + '; '.join(hours))
            if schedule.get('paused') or not schedule.get('enabled'):
                parts.append('Automatic pickup scheduling is currently paused or disabled.')
            if schedule.get('closed_dates'):
                parts.append('Recorded closure dates: ' + ', '.join(map(str, schedule['closed_dates'])))
        parts.append('Check available pickup slots at checkout; recorded weekly hours do not guarantee the stall is open now.')
        return {'reply': '\n'.join(parts), 'action': None,
                'search_context': encode_context('merchant', name)}
    query = select(MenuItem.name, MenuItem.description, MenuItem.price, MenuItem.is_available, Merchant.name).join(
        Merchant, MenuItem.merchant_id == Merchant.id).where(*public, MenuItem.approval_status == 'approved',
            MenuItem.name.icontains(target, autoescape=True)).limit(6)
    if plan.merchant:
        query = query.where(Merchant.name == plan.merchant)
    rows = (await db.execute(query)).all()
    if len(rows) != 1:
        return _choose(rows, dish=True)
    name, description, price, available, merchant = rows[0]
    return {'reply': f'{name} — {merchant}\nRM{float(price):.2f} · {"Available" if available else "Sold out"}\n'
            f'Merchant-provided description: {description or "No description or ingredient list has been provided."}\n'
            'Descriptions may not list every ingredient. Confirm allergies and cross-contact with the merchant.', 'action': None,
            'search_context': encode_context('dish', name, merchant)}


def _choose(rows, dish=False):
    if not rows:
        return {'reply': 'I could not find that in the public catalogue. Please give the dish or stall name as shown on the website.', 'action': None}
    names = [f'{row[0]} ({row[4]})' if dish else row[0] for row in rows]
    return {'reply': 'Please specify which one you mean:\n' + '\n'.join(names), 'action': None}
