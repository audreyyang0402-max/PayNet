"""In-app conversations between customers, merchants and admin.

Deliberately NOT an open "message anyone" tool: a customer<->merchant thread
is always anchored to one real order between the two of them -- a merchant
can never browse and cold-message an arbitrary customer, and neither side
has to invent a pretext to reach the other, since there's always a genuine
order behind the thread. Either side can also always reach admin through a
separate "support" thread for anything that isn't about a specific order.

Admin never becomes a third voice inside a customer<->merchant thread. It
gets full read access to every conversation (oversight) plus the power to
flag/close one that's being misused, which is enough to "keep the
environment safe" without admin pretending to be a participant in someone
else's 1:1.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from models import Conversation, ConversationMessage, Merchant, Order, User

MAX_MESSAGE_LENGTH = 1000


def _conversation_dict(conversation: Conversation, *, customer_name: Optional[str],
                       merchant_name: Optional[str], order_number: Optional[str]) -> dict:
    return {
        "id": str(conversation.id), "kind": conversation.kind, "status": conversation.status,
        "order_id": str(conversation.order_id) if conversation.order_id else None,
        "order_number": order_number,
        "customer_id": str(conversation.customer_id) if conversation.customer_id else None,
        "customer_name": customer_name,
        "merchant_id": str(conversation.merchant_id) if conversation.merchant_id else None,
        "merchant_name": merchant_name,
        "created_at": conversation.created_at.isoformat() if conversation.created_at else None,
        "last_message_at": conversation.last_message_at.isoformat() if conversation.last_message_at else None,
        "flag_reason": conversation.flag_reason,
    }


def _message_dict(message: ConversationMessage) -> dict:
    return {
        "id": str(message.id), "sender_id": str(message.sender_id), "sender_role": message.sender_role,
        "body": message.body, "created_at": message.created_at.isoformat() if message.created_at else None,
    }


async def get_or_create_order_conversation(db: AsyncSession, order: Order) -> Conversation:
    """One thread per order, shared by that order's customer and merchant.
    Always called with a real order -- that's what rules out a cold DM."""
    existing = (await db.execute(
        select(Conversation).where(Conversation.order_id == order.id, Conversation.kind == "customer_merchant")
    )).scalars().first()
    if existing:
        return existing
    conversation = Conversation(kind="customer_merchant", customer_id=order.customer_id,
                                merchant_id=order.merchant_id, order_id=order.id, status="open")
    db.add(conversation)
    await db.flush()
    return conversation


async def get_or_create_support_conversation(db: AsyncSession, user: User, role: str,
                                              merchant: Optional[Merchant] = None) -> Conversation:
    """One shared "talk to admin" thread per account -- any admin can read
    and reply, it isn't owned by a specific admin. Reuses the existing thread
    unless an admin has closed it, in which case a fresh one opens rather
    than leaving the user permanently unable to reach support."""
    if role == "merchant":
        if merchant is None:
            raise ValueError("merchant is required for a merchant support thread")
        where = (Conversation.kind == "support", Conversation.merchant_id == merchant.id,
                Conversation.customer_id.is_(None))
    else:
        where = (Conversation.kind == "support", Conversation.customer_id == user.id,
                Conversation.merchant_id.is_(None))
    existing = (await db.execute(
        select(Conversation).where(*where).order_by(Conversation.created_at.desc())
    )).scalars().first()
    if existing and existing.status != "closed":
        return existing
    if role == "merchant":
        conversation = Conversation(kind="support", merchant_id=merchant.id, customer_id=None, status="open")
    else:
        conversation = Conversation(kind="support", customer_id=user.id, merchant_id=None, status="open")
    db.add(conversation)
    await db.flush()
    return conversation


def participant_role(conversation: Conversation, user: User, own_merchant: Optional[Merchant]) -> Optional[str]:
    """Which capacity (if any) lets `user` read/act on this conversation.
    Returns "customer", "merchant", "admin", or None. Only covers access --
    whether that capacity may also post a message is can_post()'s job."""
    if conversation.customer_id and conversation.customer_id == user.id:
        return "customer"
    if conversation.merchant_id and own_merchant and conversation.merchant_id == own_merchant.id:
        return "merchant"
    if user.role == "admin":
        return "admin"
    return None


def can_post(conversation: Conversation, role: str) -> bool:
    if conversation.status == "closed":
        return False
    if conversation.kind == "customer_merchant":
        return role in ("customer", "merchant")
    if conversation.kind == "support":
        return role in ("customer", "merchant", "admin")
    return False


async def post_message(db: AsyncSession, conversation: Conversation, sender: User, role: str, body: str) -> ConversationMessage:
    body = body.strip()
    if not body:
        raise ValueError("Message cannot be empty.")
    message = ConversationMessage(conversation_id=conversation.id, sender_id=sender.id,
                                  sender_role=role, body=body[:MAX_MESSAGE_LENGTH])
    db.add(message)
    conversation.last_message_at = datetime.now(timezone.utc)
    await db.flush()
    return message


async def list_messages(db: AsyncSession, conversation: Conversation) -> list[dict]:
    rows = (await db.execute(
        select(ConversationMessage).where(ConversationMessage.conversation_id == conversation.id)
        .order_by(ConversationMessage.created_at)
    )).scalars().all()
    return [_message_dict(row) for row in rows]


async def get_conversation(db: AsyncSession, conversation_id: uuid.UUID) -> Optional[Conversation]:
    return (await db.execute(select(Conversation).where(Conversation.id == conversation_id))).scalars().first()


async def list_for_customer(db: AsyncSession, customer: User) -> list[dict]:
    rows = (await db.execute(
        select(Conversation, Merchant.name, Order.order_number)
        .outerjoin(Merchant, Merchant.id == Conversation.merchant_id)
        .outerjoin(Order, Order.id == Conversation.order_id)
        .where(Conversation.customer_id == customer.id)
        .order_by(func.coalesce(Conversation.last_message_at, Conversation.created_at).desc())
    )).all()
    return [_conversation_dict(conversation, customer_name=customer.name, merchant_name=merchant_name,
                               order_number=order_number)
            for conversation, merchant_name, order_number in rows]


async def list_for_merchant(db: AsyncSession, merchant: Merchant) -> list[dict]:
    rows = (await db.execute(
        select(Conversation, User.name, Order.order_number)
        .outerjoin(User, User.id == Conversation.customer_id)
        .outerjoin(Order, Order.id == Conversation.order_id)
        .where(Conversation.merchant_id == merchant.id)
        .order_by(func.coalesce(Conversation.last_message_at, Conversation.created_at).desc())
    )).all()
    return [_conversation_dict(conversation, customer_name=customer_name, merchant_name=merchant.name,
                               order_number=order_number)
            for conversation, customer_name, order_number in rows]


async def list_for_admin(db: AsyncSession) -> list[dict]:
    """Every conversation on the platform, for oversight -- read-only from
    admin's side, never a channel admin posts into except a support thread."""
    rows = (await db.execute(
        select(Conversation, User.name, Merchant.name, Order.order_number)
        .outerjoin(User, User.id == Conversation.customer_id)
        .outerjoin(Merchant, Merchant.id == Conversation.merchant_id)
        .outerjoin(Order, Order.id == Conversation.order_id)
        .order_by(func.coalesce(Conversation.last_message_at, Conversation.created_at).desc())
    )).all()
    return [_conversation_dict(conversation, customer_name=customer_name, merchant_name=merchant_name,
                               order_number=order_number)
            for conversation, customer_name, merchant_name, order_number in rows]


async def set_conversation_status(db: AsyncSession, conversation: Conversation, status: str,
                                  admin: User, reason: Optional[str] = None) -> None:
    conversation.status = status
    if status == "closed":
        conversation.flag_reason = reason
        conversation.flagged_by_admin_id = admin.id
        conversation.flagged_at = datetime.now(timezone.utc)
    else:
        conversation.flag_reason = None
        conversation.flagged_by_admin_id = None
        conversation.flagged_at = None
    await db.flush()
