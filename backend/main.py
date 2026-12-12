import os
import asyncio
import base64
import binascii
import io
import logging
import secrets
import hashlib
import json
import csv
import hmac
from decimal import Decimal
from datetime import datetime, date, timedelta, timezone
import httpx as httpx_client
from fastapi import UploadFile, File, Form, HTTPException, Request, Header
import shutil

from fastapi import FastAPI, Depends, Query, status, BackgroundTasks
from fastapi.staticfiles import StaticFiles
from fastapi.responses import Response
from fastapi.middleware.cors import CORSMiddleware
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.util import get_remote_address
from slowapi.errors import RateLimitExceeded
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import and_, case, delete, func, or_, update, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.future import select
from sqlalchemy.orm import selectinload
from pydantic import BaseModel, ConfigDict, EmailStr, Field
from typing import List, Optional, Literal
from uuid import UUID

from supabase import create_client, Client
from PIL import Image, ImageOps
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from database import engine, get_db
from models import Base, User, Merchant, MenuItem, DailyFoodLog, DailyItemStock, SurplusOffer, PickupSlot, Order, OrderItem, Event, EventMerchant, RefundRequest, RefundAuditEvent, AdminAuditLog, Promotion, Conversation, ConversationMessage, OrderRating, SDGMetric
from admin_audit import log_admin_action, is_super_admin
import messaging
from promotions import router as promotions_router, MIGRATIONS as PROMOTION_MIGRATIONS, active_promotions, public_offer, discounted_price, money

from auth import hash_password, verify_password, create_access_token, get_current_user, get_current_user_optional, DELETED_EMAIL_DOMAIN, validate_password, password_stamp
from email_verification import check_code, normalize_email
from email_service import send_order_ready_email
from pickup_schedule import MYT as PICKUP_MYT, PickupSchedule, candidate_times, default_schedule, is_closed
import receipt_check
import wait_time

logger = logging.getLogger(__name__)

# Precomputed once at startup. Used only to equalize /auth/login response timing when
# no matching account exists, so timing can't reveal which emails are registered.
_LOGIN_TIMING_DUMMY_HASH = hash_password("dummy-password-for-timing-safety-only")

from auth_endpoints import (
    SendVerificationRequest,
    VerifyCodeRequest,
    DeleteAccountRequest,
    send_verification,
    verify_code,
    delete_account, DeleteCodeRequest, send_delete_code,
    ChangePasswordRequest, change_password,
)


from contextlib import asynccontextmanager


from startup_migrations import ORDER_STATUS_VALUES, ORDER_STATUS_CONSTRAINT_MIGRATION, STARTUP_MIGRATIONS as BASE_STARTUP_MIGRATIONS
STARTUP_MIGRATIONS = [*BASE_STARTUP_MIGRATIONS, *PROMOTION_MIGRATIONS]


async def run_startup_migration(statement: str, max_attempts: int = 5) -> None:
    """Run one DDL statement per transaction, retrying deployment-time lock conflicts."""
    for attempt in range(max_attempts):
        try:
            # One transaction per statement is deliberate: a blue/green deploy has
            # an old instance serving queries while the new one starts. Holding an
            # orders lock while later requesting a merchants lock can deadlock with
            # those live queries. Committing each statement releases its table lock.
            async with engine.begin() as connection:
                await connection.execute(text("SET LOCAL lock_timeout = '8s'"))
                await connection.execute(text(statement))
            return
        except DBAPIError as exc:
            message = str(exc).lower()
            retryable = any(marker in message for marker in (
                "deadlock detected", "lock timeout", "could not obtain lock",
            ))
            if not retryable or attempt == max_attempts - 1:
                raise
            delay = 1.5 * (attempt + 1)
            logger.warning("Startup migration lock conflict; retrying in %.1fs (%s/%s)", delay, attempt + 1, max_attempts)
            await asyncio.sleep(delay)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Idempotent lightweight migrations for fields introduced after the
    # original Supabase schema was created.
    for statement in STARTUP_MIGRATIONS:
        await run_startup_migration(statement)
    yield

# docs_url/redoc_url/openapi_url disabled: this is a backend-only API with no
# need to publish a public map of every route and parameter to anyone who asks.
app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.include_router(promotions_router)

# This limiter is per process; it does not coordinate across app instances.
limiter = Limiter(key_func=get_remote_address)
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

# Fresh deployments may not contain this runtime-created directory.
os.makedirs("uploads", exist_ok=True)
app.mount("/uploads", StaticFiles(directory="uploads"), name="uploads")

SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_KEY = os.getenv("SUPABASE_SERVICE_ROLE_KEY")
supabase: Client = create_client(SUPABASE_URL, SUPABASE_KEY) if SUPABASE_URL and SUPABASE_KEY else None

ALLOWED_IMAGE_CONTENT_TYPES = {"image/jpeg", "image/png", "image/webp"}
MAX_IMAGE_BYTES = 5 * 1024 * 1024


def validate_menu_image_url(image_url: Optional[str]) -> Optional[str]:
    """Keep menu payloads small and restrict images to normal web URLs."""
    if not image_url or not image_url.strip():
        return None

    value = image_url.strip()
    if value.lower().startswith("data:"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Embedded base64 images are not supported. Upload the image file instead.",
        )
    if len(value) > 2048 or not value.lower().startswith(("https://", "http://", "/uploads/")):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Image must use a valid http(s) URL.",
        )
    return value


def public_menu_item(item: MenuItem, promotion=None) -> dict:
    """Serialize a menu item without leaking legacy multi-megabyte data URLs.

    Deliberately omits `created_at`: when a menu item was added is admin-only
    information (see /admin/merchants/{merchant_id}/items), and this
    serializer is shared by both the merchant's own dashboard and the public
    customer marketplace, so it must never appear here even in the raw JSON.
    """
    image_url = item.image_url
    if image_url and image_url.lstrip().lower().startswith("data:"):
        image_url = f"/menu-items/{item.id}/image"
    return {
        "id": str(item.id),
        "merchant_id": str(item.merchant_id),
        "name": item.name,
        "description": item.description,
        "price": float(item.price),
        "promotion": public_offer(promotion, item.price) if promotion else None,
        "image_url": image_url,
        "is_available": item.is_available,
    }

PUBLIC_BUCKET = os.getenv("SUPABASE_PUBLIC_BUCKET", "uploads")      # QR codes, menu photos, banners: meant to be public
RECEIPT_BUCKET = os.getenv("SUPABASE_RECEIPT_BUCKET", "receipts")   # payment receipts: PRIVATE bucket, signed links only
RECEIPT_LINK_SECONDS = 60 * 60


def detect_image(data: bytes):
    """Decide the image type from the file's first bytes, never from the filename or the browser's claim."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png", "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg", "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp", "image/webp"
    return None


DISPLAY_IMAGE_MAX_DIMENSION = 1280  # px on the longer side — plenty for thumbnails and detail views alike
DISPLAY_IMAGE_JPEG_QUALITY = 82


def compress_display_image(file_bytes: bytes, ext: str, content_type: str):
    """
    Shrink a food-photo / banner upload down to something fast to load on campus wifi.
    Vendors often upload straight-from-phone photos (several MB, 4000px+ wide) that are
    only ever shown in small cards — this resizes to a sane max dimension and re-encodes
    at a reasonable quality so the marketplace stops shipping multi-megabyte thumbnails.
    Never used for QR codes or payment receipts, which need to stay pixel-accurate.
    """
    try:
        image = Image.open(io.BytesIO(file_bytes))
        image = ImageOps.exif_transpose(image)  # bake in correct orientation, strip EXIF bloat

        if image.width > DISPLAY_IMAGE_MAX_DIMENSION or image.height > DISPLAY_IMAGE_MAX_DIMENSION:
            image.thumbnail((DISPLAY_IMAGE_MAX_DIMENSION, DISPLAY_IMAGE_MAX_DIMENSION), Image.LANCZOS)

        has_alpha = image.mode in ("RGBA", "LA") or (image.mode == "P" and "transparency" in image.info)
        buffer = io.BytesIO()
        if has_alpha:
            image = image.convert("RGBA")
            image.save(buffer, format="PNG", optimize=True)
            new_ext, new_content_type = "png", "image/png"
        else:
            image = image.convert("RGB")
            image.save(buffer, format="JPEG", quality=DISPLAY_IMAGE_JPEG_QUALITY, optimize=True)
            new_ext, new_content_type = "jpg", "image/jpeg"

        compressed = buffer.getvalue()
        # Guard against the rare case a tiny/already-optimized image grows back — keep the smaller one.
        if len(compressed) < len(file_bytes):
            return compressed, new_ext, new_content_type
        return file_bytes, ext, content_type
    except Exception:
        # Never let a photo-compression hiccup block the upload — fall back to the original file.
        logger.exception("Image compression failed; storing the original file instead")
        return file_bytes, ext, content_type


async def upload_to_supabase(file: UploadFile, private: bool = False, optimize_for_display: bool = False, folder: str = "images") -> str:
    """Validate an image and store it. Public uploads return a public URL; private ones return a storage path."""
    if not supabase:
        raise HTTPException(status_code=500, detail="Supabase Storage client is not configured on the backend.")
    file_bytes = await file.read(MAX_IMAGE_BYTES + 1)
    if len(file_bytes) > MAX_IMAGE_BYTES:
        raise HTTPException(status_code=413, detail="Image must be 5 MB or smaller.")
    detected = detect_image(file_bytes)
    if not detected:
        raise HTTPException(status_code=400, detail="Only JPG, PNG, and WebP images are supported.")
    ext, content_type = detected
    if optimize_for_display and not private:
        file_bytes, ext, content_type = compress_display_image(file_bytes, ext, content_type)
    bucket = RECEIPT_BUCKET if private else PUBLIC_BUCKET
    safe_folder = "/".join(part for part in folder.split("/") if part and part not in (".", "..")) or "images"
    file_path = f"{safe_folder}/{secrets.token_hex(12)}.{ext}"
    try:
        supabase.storage.from_(bucket).upload(path=file_path, file=file_bytes, file_options={"content-type": content_type})
        if private:
            return file_path
        public_url = supabase.storage.from_(bucket).get_public_url(file_path)
        if isinstance(public_url, dict):
            public_url = public_url.get("publicUrl") or public_url.get("data", {}).get("publicUrl")
        if not public_url:
            raise HTTPException(status_code=500, detail="Failed to generate public URL from Supabase.")
        return str(public_url)
    except HTTPException:
        raise
    except Exception:
        logger.exception("Supabase storage upload failed")
        raise HTTPException(status_code=502, detail="Could not store the image. Please try again.")


def receipt_link(stored: Optional[str]) -> Optional[str]:
    """Old rows hold full public URLs; new rows hold a private path that gets a 1-hour signed link."""
    if not stored:
        return None
    if stored.startswith("http") or not supabase:
        return stored if stored.startswith("http") else None
    try:
        signed = supabase.storage.from_(RECEIPT_BUCKET).create_signed_url(stored, RECEIPT_LINK_SECONDS)
        if isinstance(signed, dict):
            return signed.get("signedURL") or signed.get("signedUrl")
        return str(signed)
    except Exception:
        logger.exception("Could not sign receipt link")
        return None


REFUND_ENCRYPTION_AAD = b"payvolution-refund-v1"


def _refund_encryption_key() -> bytes:
    """Load the dedicated 256-bit key used only for refund payout details."""
    encoded = os.getenv("REFUND_DATA_ENCRYPTION_KEY", "").strip()
    if not encoded:
        raise HTTPException(status_code=503, detail="Online refund details are temporarily unavailable. Please contact support.")
    try:
        padded = encoded + "=" * (-len(encoded) % 4)
        key = base64.urlsafe_b64decode(padded.encode("ascii"))
    except (ValueError, UnicodeError, binascii.Error):
        key = b""
    if len(key) != 32:
        logger.error("REFUND_DATA_ENCRYPTION_KEY must decode to exactly 32 bytes")
        raise HTTPException(status_code=503, detail="Online refund details are temporarily unavailable. Please contact support.")
    return key


def encrypt_refund_value(value: str) -> str:
    value = value.strip()
    nonce = os.urandom(12)
    encrypted = AESGCM(_refund_encryption_key()).encrypt(nonce, value.encode("utf-8"), REFUND_ENCRYPTION_AAD)
    return "v1." + base64.urlsafe_b64encode(nonce + encrypted).decode("ascii")


def decrypt_refund_value(value: Optional[str]) -> Optional[str]:
    if not value:
        return None
    try:
        version, encoded = value.split(".", 1)
        if version != "v1":
            raise ValueError("unsupported encryption version")
        packed = base64.urlsafe_b64decode(encoded.encode("ascii"))
        return AESGCM(_refund_encryption_key()).decrypt(packed[:12], packed[12:], REFUND_ENCRYPTION_AAD).decode("utf-8")
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Could not decrypt refund payout data")
        raise HTTPException(status_code=500, detail="Refund payout details could not be read safely.") from exc


# --- ORDER RULES ---

MALAYSIA_TZ = timezone(timedelta(hours=8))   # Malaysia has no daylight saving
DRAFT_HOLD_MINUTES = 15                       # an unpaid checkout keeps its pickup place this long

# The only moves a stall may make. Drafts become pending_verification only when the customer uploads a receipt.
ORDER_TRANSITIONS = {
    "pending_verification": {"preparing", "rejected"},
    "pending": {"preparing", "rejected"},
    "preparing": {"ready"},
    "ready": {"completed"},
}

TERMINAL_ORDER_STATUSES = ("completed", "rejected", "cancelled", "cancelled_timeout")
REFUND_ELIGIBLE_REJECTION_REASONS = {"item_sold_out", "stall_unable", "other"}

REFUND_STATUS_LABELS = {
    "awaiting_customer": "Choose refund method",
    "pending_admin_approval": "Waiting for admin approval",
    "awaiting_refund": "Approved — waiting for merchant refund",
    "proof_submitted": "Refund proof uploaded",
    "customer_confirmed": "Customer confirmed refund",
    "disputed": "Customer reported a problem",
    "verified": "Refund verified and closed",
}


def serialize_refund(refund: RefundRequest, viewer_role: str) -> dict:
    """Role-aware refund response. Payout secrets never appear in customer payloads."""
    data = {
        "id": str(refund.id),
        "order_id": str(refund.order_id),
        "customer_id": str(refund.customer_id),
        "merchant_id": str(refund.merchant_id),
        "amount": float(refund.amount),
        "status": refund.status,
        "status_label": REFUND_STATUS_LABELS.get(refund.status, refund.status),
        "method": refund.method,
        "reason": refund.reason,
        "rejection_note": refund.rejection_note,
        "account_last4": refund.account_last4,
        "proof_url": receipt_link(refund.proof_path),
        "merchant_note": refund.merchant_note,
        "customer_dispute_note": refund.customer_dispute_note,
        "admin_note": refund.admin_note if viewer_role in ("merchant", "admin") else None,
        "created_at": refund.created_at.isoformat() if refund.created_at else None,
        "requested_at": refund.requested_at.isoformat() if refund.requested_at else None,
        "proof_uploaded_at": refund.proof_uploaded_at.isoformat() if refund.proof_uploaded_at else None,
        "customer_responded_at": refund.customer_responded_at.isoformat() if refund.customer_responded_at else None,
        "admin_approved_at": refund.admin_approved_at.isoformat() if refund.admin_approved_at else None,
        "verified_at": refund.verified_at.isoformat() if refund.verified_at else None,
    }
    # A merchant must never receive payout details until an admin has approved
    # this specific refund request. Admins can inspect them during review.
    can_view_payout = viewer_role == "admin" or (
        viewer_role == "merchant" and refund.admin_approved_at is not None
    )
    if can_view_payout:
        data.update({
            "legal_name": decrypt_refund_value(refund.legal_name_encrypted),
            "bank_name": decrypt_refund_value(refund.bank_name_encrypted),
            "account_number": decrypt_refund_value(refund.account_number_encrypted),
            "duitnow_qr_url": receipt_link(refund.duitnow_qr_path),
        })
    return data


async def require_refund_access(refund: RefundRequest, current_user: User, db: AsyncSession) -> str:
    if current_user.role == "admin":
        return "admin"
    if refund.customer_id == current_user.id:
        return "customer"
    if current_user.role == "merchant":
        merchant = (await db.execute(
            select(Merchant).where(Merchant.id == refund.merchant_id, Merchant.user_id == current_user.id)
        )).scalars().first()
        if merchant and refund.admin_approved_at is not None:
            return "merchant"
    raise HTTPException(status_code=404, detail="Refund case not found.")


def record_refund_event(
    db: AsyncSession,
    refund: RefundRequest,
    actor: User,
    action: str,
    from_status: Optional[str],
    note: Optional[str] = None,
    evidence_path: Optional[str] = None,
) -> None:
    """Append a non-sensitive state transition to the refund audit trail."""
    db.add(RefundAuditEvent(
        refund_id=refund.id,
        actor_user_id=actor.id,
        actor_role=actor.role,
        action=action,
        from_status=from_status,
        to_status=refund.status,
        note=(note or "").strip()[:1000] or None,
        evidence_path=evidence_path,
    ))


def serialize_refund_event(event: RefundAuditEvent, include_evidence: bool = False) -> dict:
    return {
        "id": str(event.id),
        "action": event.action,
        "actor_role": event.actor_role,
        "from_status": event.from_status,
        "to_status": event.to_status,
        "note": event.note,
        "evidence_url": receipt_link(event.evidence_path) if include_evidence else None,
        "created_at": event.created_at.isoformat() if event.created_at else None,
    }


def new_order_number() -> str:
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"   # no 0/O or 1/I mix-ups
    return "#EX-" + "".join(secrets.choice(alphabet) for _ in range(8))


def as_malaysia_time(when: datetime) -> datetime:
    """A time with no zone (e.g. from <input type=datetime-local>) means Malaysia time, not UTC."""
    return when.replace(tzinfo=MALAYSIA_TZ) if when.tzinfo is None else when


async def release_slot(order, db: AsyncSession):
    if order.pickup_slot_id:
        # Use one atomic UPDATE instead of taking a second row lock after the
        # order has already been locked. Opposite lock ordering during checkout
        # can otherwise deadlock a merchant rejection.
        await db.execute(
            update(PickupSlot)
            .where(
                PickupSlot.id == order.pickup_slot_id,
                PickupSlot.current_bookings > 0,
            )
            .values(current_bookings=PickupSlot.current_bookings - 1)
        )


async def expire_stale_drafts(db: AsyncSession):
    """Cancel checkouts that were never paid, so they stop blocking pickup slots."""
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=DRAFT_HOLD_MINUTES)
    stale = (await db.execute(
        select(Order).where(Order.status == "draft", Order.created_at < cutoff).with_for_update(skip_locked=True)
    )).scalars().all()
    for order in stale:
        order.status = "cancelled"
        await release_slot(order, db)
    if stale:
        await db.commit()


async def anonymize_account(user, db: AsyncSession):
    """Close an account but keep order history intact (orders still point at this row). Does not commit."""
    merchant_ids = [m.id for m in (await db.execute(select(Merchant).where(Merchant.user_id == user.id))).scalars().all()]
    involved = Order.customer_id == user.id
    if merchant_ids:
        involved = or_(involved, Order.merchant_id.in_(merchant_ids))
    for order in (await db.execute(select(Order).where(involved, Order.status.in_(["draft", "pending_verification", "pending"])))).scalars().all():
        order.status = "cancelled"
        await release_slot(order, db)
    if merchant_ids:
        await db.execute(update(Merchant).where(Merchant.id.in_(merchant_ids)).values(is_active=False))
        await db.execute(update(MenuItem).where(MenuItem.merchant_id.in_(merchant_ids)).values(is_available=False))
    user.name = "Deleted User"
    user.email = f"deleted-{user.id}@{DELETED_EMAIL_DOMAIN}"
    user.phone_number = None
    user.password_hash = hash_password(secrets.token_urlsafe(32))
    user.is_deleted = True
    user.deleted_at = datetime.now(timezone.utc)


app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "https://payvolution.app",
        "https://www.payvolution.app",
        "https://pay-net-iota.vercel.app",
        "http://localhost:3000",
        "http://localhost:5000",
        "http://127.0.0.1:3000",
    ], 
    allow_credentials=True, 
    allow_methods=["*"], 
    allow_headers=["*"], 
)

class UserCreate(BaseModel):
    name: str
    phone_number: str | None = None
    email: EmailStr
    password: str
    verification_code: str
    role: str = "customer"

class UserUpdate(BaseModel):
    email: Optional[EmailStr] = None
    phone_number: Optional[str] = None
    password: Optional[str] = None

class MerchantProfileUpdate(BaseModel):
    email: Optional[EmailStr] = None
    phone_number: Optional[str] = None
    password: Optional[str] = None
    store_name: Optional[str] = None
    description: Optional[str] = None
    location: Optional[str] = None

class MerchantRegisterRequest(BaseModel):
    name: str
    email: EmailStr
    password: str
    store_name: str
    location: Optional[str] = None
    description: Optional[str] = None
    verification_code: str
    role: str = "merchant"

class LoginRequest(BaseModel):
    email: EmailStr
    password: str

class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user_id: str
    role: str
    name: str

class MerchantCreate(BaseModel):
    user_id: UUID
    name: str
    description: Optional[str] = None
    location: Optional[str] = None

# Public merchant data includes the merchant ID because customers need it to
# load menus and pickup slots. It does not expose the owner's user ID.
class MerchantPublic(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    location: Optional[str] = None
    description: Optional[str] = None
    duitnow_qr_url: Optional[str] = None
    is_active: Optional[bool] = True
    # Weekly operating hours -- surfaced so customers (and the stall's own
    # profile) can see exactly when pickup slots get auto-generated, instead
    # of only seeing the slots themselves with no sense of the pattern.
    operating_hours: Optional[dict] = None

class MenuItemCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: Optional[str] = Field(default=None, max_length=1000)
    price: float = Field(gt=0, le=10000)
    image_url: Optional[str] = None
    is_available: bool = True


class DailyFoodLogInput(BaseModel):
    service_date: date
    was_offered: bool
    prepared_portions: int = Field(ge=0, le=10000)
    unsold_portions: int = Field(ge=0, le=10000)
    discarded_portions: int = Field(ge=0, le=10000)
    sold_out: bool = False


class DailyStockInput(BaseModel):
    service_date: date
    total_portions: Optional[int] = Field(default=None, ge=0, le=10000)


class AssistantQuestion(BaseModel):
    confirm_support: bool = False
    transcript: str = Field(default="", max_length=16000)
    message: str = Field(min_length=1, max_length=300)
    search_context: Optional[str] = Field(default=None, max_length=300)


class ConversationMessageInput(BaseModel):
    message: str = Field(min_length=1, max_length=messaging.MAX_MESSAGE_LENGTH)


class ConversationStatusInput(BaseModel):
    status: Literal["open", "closed"]
    reason: Optional[str] = Field(default=None, max_length=300)


class SurplusOfferCreate(BaseModel):
    menu_item_id: UUID
    pickup_slot_id: UUID
    sale_price: Decimal = Field(gt=0, max_digits=10, decimal_places=2)
    total_portions: int = Field(ge=1, le=1000)
    max_orders: int = Field(default=100, ge=1, le=1000)
    expires_at: datetime
    confirm_safe_to_sell: bool

class OrderItemCreate(BaseModel):
    menu_item_id: UUID
    quantity: int = Field(default=1, ge=1, le=50)
    expected_price: Decimal | None = Field(default=None, gt=0, max_digits=10, decimal_places=2)
    special_instructions: Optional[str] = Field(default=None, max_length=300)
    surplus_offer_id: Optional[UUID] = None

class OrderCreate(BaseModel):
    checkout_key: UUID | None = None
    merchant_id: UUID
    pickup_slot_id: UUID
    items: List[OrderItemCreate] = Field(min_length=1, max_length=50)

class PickupSlotCreate(BaseModel):
    time_slot: datetime
    max_capacity: int = Field(default=10, ge=1, le=500)

class PickupSlotBatchCreate(BaseModel):
    slots: List[PickupSlotCreate] = Field(min_length=1, max_length=500)

class ForgotPasswordRequest(BaseModel):
    email: str
    new_password: str
    verification_code: str

class SendCodeRequest(BaseModel):
    email: EmailStr
    purpose: Literal["register", "reset"]


class OrderStatusUpdate(BaseModel):
    status: Literal["preparing", "ready", "completed", "rejected"]
    rejection_reason: Optional[Literal["invalid_payment", "item_sold_out", "stall_unable", "other"]] = None
    rejection_note: Optional[str] = Field(default=None, max_length=500)


class RefundCustomerResponse(BaseModel):
    action: Literal["confirm", "dispute"]
    note: Optional[str] = Field(default=None, max_length=1000)


class RefundAdminReview(BaseModel):
    action: Literal["approve", "verify", "reopen"]
    note: Optional[str] = Field(default=None, max_length=1000)


class EventCreate(BaseModel):
    name: str
    description: Optional[str] = None
    location: str
    event_date: date
    start_time: datetime
    end_time: datetime
    banner_image_url: Optional[str] = None
    merchant_ids: List[UUID] = []

class EventMerchantAdd(BaseModel):
    merchant_id: UUID
    stall_number: Optional[str] = None

class RoleUpdateRequest(BaseModel):
    role: Literal["admin", "merchant", "customer"]
    store_name: Optional[str] = None    # Required when promoting to merchant
    location: Optional[str] = None
    description: Optional[str] = None



@app.get("/")
def read_root():
    return {"message": "Click & Collect API is running"}


# --- PHASE 5: RECOMMENDATION ROUTE ---
@app.get("/recommendations/pickup-availability")
async def recommendation_pickup_availability(db: AsyncSession = Depends(get_db)):
    rows = await db.execute(select(PickupSlot.merchant_id).join(Merchant, Merchant.id == PickupSlot.merchant_id).where(
        PickupSlot.time_slot > datetime.now(timezone.utc), PickupSlot.is_bookable == True,
        PickupSlot.current_bookings < PickupSlot.max_capacity,
        Merchant.is_active == True, Merchant.is_preview == False, Merchant.is_deleted == False).distinct())
    return [str(row[0]) for row in rows]


@app.get("/recommendations/items")
async def get_recommended_items(
    recent: bool = False,
    limit: int = Query(default=20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    current_user: Optional[User] = Depends(get_current_user_optional),
):
    # Public aggregate counts only: never expose individual customer/order data.
    quantity = func.sum(OrderItem.quantity)
    item_display_filters = (
        MenuItem.is_available == True, MenuItem.price > 0,
        MenuItem.image_url.isnot(None), func.length(func.trim(MenuItem.image_url)) > 0,
        Merchant.is_active == True,
    )
    base_filters = (
        Order.status == "completed", Order.created_at >= datetime.now(timezone.utc) - timedelta(days=30),
        *item_display_filters,
    )
    if recent:
        rows = await db.execute(
            select(MenuItem.id, quantity.label("quantity"))
            .join(OrderItem, OrderItem.menu_item_id == MenuItem.id)
            .join(Order, Order.id == OrderItem.order_id)
            .join(Merchant, Merchant.id == MenuItem.merchant_id)
            .where(*base_filters)
            .group_by(MenuItem.id)
            .order_by(func.max(Order.created_at).desc(), MenuItem.id).limit(limit)
        )
        return [{"id": str(row.id), "quantity": int(row.quantity)} for row in rows]

    result = await db.execute(
        select(MenuItem.id, quantity.label("quantity"))
        .join(OrderItem, OrderItem.menu_item_id == MenuItem.id)
        .join(Order, Order.id == OrderItem.order_id)
        .join(Merchant, Merchant.id == MenuItem.merchant_id)
        .where(*base_filters)
        .group_by(MenuItem.id).order_by(quantity.desc(), MenuItem.id).limit(max(limit, 100))
    )
    # This is the anonymous/cold-start baseline: campus-wide popularity over the
    # last 30 days. Every visitor gets at least this; it's also what everyone
    # got before personalization existed.
    global_scores: dict = {row.id: int(row.quantity) for row in result}

    personal_scores: dict = {}
    if current_user is not None and current_user.role == "customer":
        # "Customers who ordered what you've ordered also ordered..." -- a plain,
        # explainable co-occurrence score, not a trained model: find every order
        # this customer has completed, then look at what OTHER customers bought
        # alongside those same dishes. No separate ML library or training step,
        # same transparent-over-fancy spirit as the food-planning forecaster.
        my_recent_items = (await db.execute(
            select(OrderItem.menu_item_id).join(Order, Order.id == OrderItem.order_id)
            .where(Order.customer_id == current_user.id, Order.status == "completed",
                   Order.created_at >= datetime.now(timezone.utc) - timedelta(days=90))
            .distinct()
        )).scalars().all()

        if my_recent_items:
            sibling_orders = select(OrderItem.order_id).where(OrderItem.menu_item_id.in_(my_recent_items)).distinct().subquery()
            co_quantity = func.sum(OrderItem.quantity)
            co_result = await db.execute(
                select(MenuItem.id, co_quantity.label("quantity"))
                .join(OrderItem, OrderItem.menu_item_id == MenuItem.id)
                .join(Order, Order.id == OrderItem.order_id)
                .join(Merchant, Merchant.id == MenuItem.merchant_id)
                .where(*base_filters, OrderItem.order_id.in_(select(sibling_orders.c.order_id)))
                .group_by(MenuItem.id)
            )
            personal_scores = {row.id: int(row.quantity) for row in co_result}

            # A gentle boost for the merchants this customer already orders from --
            # cheap to compute, and a real, honest signal of their own preference.
            my_merchant_ids = (await db.execute(
                select(MenuItem.merchant_id).join(OrderItem, OrderItem.menu_item_id == MenuItem.id)
                .where(OrderItem.menu_item_id.in_(my_recent_items)).distinct()
            )).scalars().all()
            if my_merchant_ids:
                # Not limited to already-popular items -- the whole point of this
                # boost is to surface a favorite stall's other dishes, popular
                # or not, not just repeat what the popularity ranking already shows.
                same_merchant_ids = (await db.execute(
                    select(MenuItem.id).join(Merchant, Merchant.id == MenuItem.merchant_id)
                    .where(MenuItem.merchant_id.in_(my_merchant_ids), *item_display_filters)
                )).scalars().all()
                for item_id in same_merchant_ids:
                    personal_scores[item_id] = personal_scores.get(item_id, 0) + 2

    # Blend: personal signal counts for more than raw popularity, but popularity
    # still matters so a customer isn't only ever shown the same few dishes.
    # Falls back to pure popularity for anyone with no history (or logged out).
    all_ids = set(global_scores) | set(personal_scores)
    blended = {item_id: global_scores.get(item_id, 0) + personal_scores.get(item_id, 0) * 3 for item_id in all_ids}
    ranked_ids = sorted(blended, key=lambda item_id: (-blended[item_id], str(item_id)))[:limit]
    return [{"id": str(item_id), "quantity": blended[item_id]} for item_id in ranked_ids]



@app.post("/users", response_model=dict)
async def create_user(user_data: UserCreate, db: AsyncSession = Depends(get_db)):
    existing_user = await db.execute(select(User).where(func.lower(func.trim(User.email)) == normalize_email(user_data.email)))
    if existing_user.scalars().first():
        raise HTTPException(status_code=400, detail="Email already registered.")
    validate_password(user_data.password)
    user_data.email = normalize_email(user_data.email)
    await check_code(db, user_data.email, "register", user_data.verification_code)

    new_user = User(
        name=user_data.name,
        email=user_data.email,
        phone_number=user_data.phone_number,
        password_hash=hash_password(user_data.password),
        role="customer",
        email_verified=True
    )
    db.add(new_user)
    try:
        await db.commit()
        await db.refresh(new_user)
        return {"id": str(new_user.id), "name": new_user.name, "email": new_user.email, "role": new_user.role}
    except Exception as e:
        await db.rollback()
        logger.exception("Database error creating user")
        raise HTTPException(status_code=400, detail="Something went wrong. Please try again.")


@app.patch("/users/me")
async def update_my_profile(
    update_data: UserUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    if update_data.email is not None and normalize_email(update_data.email) != normalize_email(current_user.email):
        raise HTTPException(400, "Changing the account email is not available here. Please contact support.")
    if update_data.email is not None:
        existing = await db.execute(select(User).where(User.email == update_data.email))
        user_with_email = existing.scalars().first()
        if user_with_email and user_with_email.id != current_user.id:
            raise HTTPException(status_code=400, detail="Email is already in use.")
        current_user.email = update_data.email

    if update_data.phone_number is not None:
        current_user.phone_number = update_data.phone_number

    if update_data.password is not None and update_data.password.strip() != "":
        raise HTTPException(400, "Use the email verification password-reset page to change your password.")

    try:
        await db.commit()
        await db.refresh(current_user)
        return {
            "message": "Profile updated successfully",
            "name": current_user.name,
            "email": current_user.email,
            "phone_number": current_user.phone_number,
            "role": current_user.role
        }
    except Exception as e:
        await db.rollback()
        logger.exception("Database error updating profile")
        raise HTTPException(status_code=400, detail="Something went wrong. Please try again.")


@app.delete("/users/me")
@app.delete("/api/users/me")
async def delete_my_account(
    payload: DeleteAccountRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    return await delete_account(payload, current_user, db)


@app.post("/users/me/deletion-code")
async def request_deletion_code(
    payload: DeleteCodeRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    return await send_delete_code(payload, current_user, db)


@app.delete("/admin/users/{user_id}")
async def admin_delete_user(
    user_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    if current_user.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin privileges required."
        )
    
    target_user = await db.get(User, user_id)
    if not target_user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found."
        )

    if target_user.role == "admin":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Administrator accounts cannot be deleted."
        )

    if target_user.id == current_user.id:
        raise HTTPException(status_code=400, detail="You cannot delete your own account here.")
    # Hard-deleting fails once the user has orders (foreign keys), and would erase sales history.
    # Anonymising keeps history, removes personal data, hides their stall and stops their logins.
    deleted_email, deleted_role = target_user.email, target_user.role
    await anonymize_account(target_user, db)
    await log_admin_action(
        db, current_user, "user.delete",
        f"Deleted account {deleted_email} ({deleted_role})",
        target_type="user", target_id=target_user.id, target_label=deleted_email,
    )
    await db.commit()
    return {"status": "success", "message": "User deleted successfully."}


@app.put("/admin/users/{user_id}/role")
async def update_user_role(
    user_id: UUID,
    payload: RoleUpdateRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    if current_user.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin privileges required."
        )
    
    target_user = await db.get(User, user_id)
    if not target_user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found."
        )

    if target_user.id == current_user.id and payload.role != "admin":
        raise HTTPException(status_code=400, detail="You cannot remove your own admin role.")
    previous_role = target_user.role
    target_user.role = payload.role

    if payload.role == "merchant":
        if not (payload.store_name or "").strip():
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="store_name is required when promoting a user to the merchant role.",
            )
        existing_merchant = (await db.execute(select(Merchant).where(Merchant.user_id == target_user.id))).scalars().first()
        if not existing_merchant:
            new_merchant = Merchant(
                user_id=target_user.id,
                name=payload.store_name.strip(),
                description=payload.description or "Campus Merchant",
                location=payload.location or "Sunway Campus"
            )
            db.add(new_merchant)
        else:
            # Update existing merchant record with supplied details
            if existing_merchant:
                existing_merchant.name = payload.store_name.strip()
                if payload.description:
                    existing_merchant.description = payload.description
                if payload.location:
                    existing_merchant.location = payload.location

    try:
        await log_admin_action(
            db, current_user, "user.role_change",
            f"Changed {target_user.email}'s role: {previous_role} → {payload.role}",
            target_type="user", target_id=target_user.id, target_label=target_user.email,
            details={"from": previous_role, "to": payload.role},
        )
        await db.commit()
        await db.refresh(target_user)
        return {"status": "success", "message": "User role updated successfully.", "role": target_user.role}
    except Exception as e:
        await db.rollback()
        logger.exception("Database error updating user role")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Something went wrong. Please try again."
        )


@app.patch("/merchants/me")
async def update_my_merchant_profile(
    update_data: MerchantProfileUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    if current_user.role != "merchant":
        raise HTTPException(status_code=403, detail="Access denied. User is not a merchant.")

    if update_data.email is not None and normalize_email(update_data.email) != normalize_email(current_user.email):
        raise HTTPException(400, "Changing the account email is not available here. Please contact support.")
    if update_data.email is not None:
        existing = await db.execute(select(User).where(User.email == update_data.email))
        user_with_email = existing.scalars().first()
        if user_with_email and user_with_email.id != current_user.id:
            raise HTTPException(status_code=400, detail="Email is already in use.")
        current_user.email = update_data.email

    if update_data.phone_number is not None:
        current_user.phone_number = update_data.phone_number

    if update_data.password is not None and update_data.password.strip() != "":
        raise HTTPException(400, "Use the email verification password-reset page to change your password.")

    result = await db.execute(select(Merchant).where(Merchant.user_id == current_user.id))
    merchant = result.scalars().first()
    
    if merchant:
        if update_data.store_name is not None and update_data.store_name != merchant.name:
            raise HTTPException(400, "The registered stall name cannot be changed.")
        if update_data.description is not None:
            merchant.description = update_data.description
        if update_data.location is not None and update_data.location != merchant.location:
            raise HTTPException(400, "The registered campus location cannot be changed.")

    try:
        await db.commit()
        await db.refresh(current_user)
        if merchant:
            await db.refresh(merchant)
            
        return {
            "message": "Merchant profile updated successfully",
            "name": current_user.name,
            "email": current_user.email,
            "phone_number": current_user.phone_number,
            "store_name": merchant.name if merchant else None,
            "description": merchant.description if merchant else None,
            "location": merchant.location if merchant else None
        }
    except Exception as e:
        await db.rollback()
        logger.exception("Database error updating merchant profile")
        raise HTTPException(status_code=400, detail="Something went wrong. Please try again.")


@app.patch("/merchants/me/qr-upload")
async def upload_merchant_qr(
    qr_file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    if current_user.role != "merchant":
        raise HTTPException(status_code=403, detail="Access denied. Merchant privileges required.")
    
    result = await db.execute(select(Merchant).where(Merchant.user_id == current_user.id))
    merchant = result.scalars().first()
    if not merchant:
        raise HTTPException(status_code=404, detail="Merchant profile not found.")

    # Upload directly to Supabase Storage bucket for permanent cloud storage
    public_url = await upload_to_supabase(qr_file)

    merchant.duitnow_qr_url = public_url
    try:
        await db.commit()
        await db.refresh(merchant)
        return {"message": "DuitNow QR uploaded successfully", "duitnow_qr_url": merchant.duitnow_qr_url}
    except Exception as e:
        await db.rollback()
        logger.exception("Database error uploading QR code")
        raise HTTPException(status_code=400, detail="Something went wrong. Please try again.")


@app.post("/merchants/menu-image")
async def upload_menu_image(
    image_file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
):
    if current_user.role != "merchant":
        raise HTTPException(status_code=403, detail="Access denied. Merchant privileges required.")

    public_url = await upload_to_supabase(image_file, optimize_for_display=True)
    return {"image_url": public_url}


@app.post("/auth/send-code")
@limiter.limit("5/minute")
async def send_verification_code(request: Request, payload: SendCodeRequest, db: AsyncSession = Depends(get_db)):
    return await send_verification(SendVerificationRequest(email=payload.email, purpose=payload.purpose), db)


@app.post("/auth/forgot-password")
@limiter.limit("5/minute")
async def forgot_password(request: Request, payload: ForgotPasswordRequest, db: AsyncSession = Depends(get_db)):
    return await verify_code(VerifyCodeRequest(email=payload.email, purpose="reset", code=payload.verification_code, password=payload.new_password), db)


@app.post("/auth/register-merchant", response_model=dict, deprecated=True)
async def register_merchant(data: MerchantRegisterRequest, db: AsyncSession = Depends(get_db)):
    """
    DEPRECATED — Merchant self-registration is no longer permitted.
    All accounts must register via /auth/verify-code as customers.
    Admins promote users to the merchant role via PUT /admin/users/{user_id}/role.
    """
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail=(
            "Merchant self-registration is disabled. "
            "Please create a standard customer account and contact an administrator "
            "to have your account upgraded to merchant."
        ),
    )


@app.get("/merchants/me/profile")
async def get_my_merchant_profile(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    if current_user.role != "merchant":
        raise HTTPException(status_code=403, detail="Access denied. User is not a merchant.")
    
    result = await db.execute(select(Merchant).where(Merchant.user_id == current_user.id))
    merchant = result.scalars().first()
    
    if not merchant:
        raise HTTPException(status_code=404, detail="No merchant profile found for this user.")
        
    return merchant


@app.post("/auth/login", response_model=TokenResponse)
@limiter.limit("5/minute")
async def login(request: Request, login_data: LoginRequest, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(User).where(func.lower(func.trim(User.email)) == normalize_email(login_data.email)))
    user = result.scalars().first()

    # Always run the (slow) bcrypt comparison, even when no account matches — using a
    # fixed dummy hash in that case — so response timing can't reveal which emails
    # are registered.
    password_ok = verify_password(login_data.password, user.password_hash if user else _LOGIN_TIMING_DUMMY_HASH)

    if not user or user.is_deleted or not password_ok:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    access_token = create_access_token(
        data={"sub": str(user.id), "role": user.role, "email": user.email, "pwd": password_stamp(user.password_hash)}
    )

    return {
        "access_token": access_token,
        "token_type": "bearer",
        "user_id": str(user.id),
        "role": user.role,
        "name": user.name
    }


@app.get("/auth/me")
async def get_me(current_user: User = Depends(get_current_user)):
    return {
        "id": str(current_user.id),
        "name": current_user.name,
        "email": current_user.email,
        "phone_number": current_user.phone_number,
        "role": current_user.role,
    }


@app.post("/auth/send-verification")
@limiter.limit("5/minute")
async def send_verification_endpoint(request: Request, req: SendVerificationRequest, db: AsyncSession = Depends(get_db)):
    return await send_verification(req, db)


@app.post("/auth/verify-code")
@limiter.limit("10/minute")
async def verify_code_endpoint(request: Request, req: VerifyCodeRequest, db: AsyncSession = Depends(get_db)):
    return await verify_code(req, db)


@app.post("/auth/change-password")
async def change_password_endpoint(
    req: ChangePasswordRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await change_password(req, current_user, db)


@app.delete("/users/me/account")
async def delete_account_endpoint(req: DeleteAccountRequest, current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await delete_account(req, current_user, db)


async def build_order_analytics(db: AsyncSession, days: int, merchant_id: UUID | None = None, customer_id: UUID | None = None):
    from customer_analytics import PAID
    from analytics_statistics import daily_statistics
    now = datetime.now(timezone.utc)
    start = now.astimezone(timezone(timedelta(hours=8))).replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=days - 1)
    filters = [Order.created_at >= start, Order.created_at <= now]
    if merchant_id is not None:
        filters.append(Order.merchant_id == merchant_id)
    if customer_id is not None:
        filters.append(Order.customer_id == customer_id)

    summary_result = await db.execute(
        select(
            func.count(Order.id),
            func.sum(case((Order.status == "completed", 1), else_=0)),
            func.coalesce(func.sum(case((Order.status.in_(PAID), Order.total_price), else_=0)), 0),
            func.count(func.distinct(Order.customer_id)),
            func.sum(case((Order.status.in_(PAID), 1), else_=0)),
        ).where(*filters)
    )
    total_orders, completed_orders, revenue, customers, confirmed_orders = summary_result.one()
    active_filters = [Order.status.in_(["pending_verification", "pending", "preparing", "ready"])]
    if merchant_id is not None:
        active_filters.append(Order.merchant_id == merchant_id)
    if customer_id is not None:
        active_filters.append(Order.customer_id == customer_id)
    active_result = await db.execute(select(func.count(Order.id)).where(*active_filters))
    active_orders = active_result.scalar_one()

    day_expr = func.date(func.timezone("Asia/Kuala_Lumpur", Order.created_at))
    trend_result = await db.execute(
        select(
            day_expr.label("day"),
            func.sum(case((Order.status.in_(PAID), 1), else_=0)).label("orders"),
            func.coalesce(func.sum(case((Order.status.in_(PAID), Order.total_price), else_=0)), 0).label("revenue"),
        ).where(*filters).group_by(day_expr).order_by(day_expr)
    )
    trend_by_day = {
        row.day.isoformat(): {"orders": int(row.orders), "revenue": round(float(row.revenue), 2)}
        for row in trend_result
    }
    trends = []
    for offset in range(days):
        day = (start.date() + timedelta(days=offset)).isoformat()
        values = trend_by_day.get(day, {"orders": 0, "revenue": 0.0})
        trends.append({"date": day, **values})

    item_filters = [Order.created_at >= start, Order.created_at <= now, Order.status.in_(PAID)]
    if merchant_id is not None:
        item_filters.append(Order.merchant_id == merchant_id)
        item_filters.append(MenuItem.merchant_id == merchant_id)
    if customer_id is not None:
        item_filters.append(Order.customer_id == customer_id)
    item_result = await db.execute(
        select(
            MenuItem.id,
            MenuItem.name,
            func.sum(OrderItem.quantity).label("quantity"),
            func.sum(OrderItem.quantity * OrderItem.price_at_order).label("revenue"),
            func.count(func.distinct(Order.id)).label("order_count"),
        ).join(OrderItem, OrderItem.menu_item_id == MenuItem.id)
        .join(Order, Order.id == OrderItem.order_id)
        .where(*item_filters).group_by(MenuItem.id, MenuItem.name)
        .order_by(func.sum(OrderItem.quantity).desc(), MenuItem.id)
    )
    top_items = [
        {"id": str(row.id), "name": row.name, "quantity": int(row.quantity), "revenue": round(float(row.revenue or 0), 2), "order_count": int(row.order_count),
         "order_share": round(100 * row.order_count / confirmed_orders, 1) if confirmed_orders else 0}
        for row in item_result
    ]
    return {
        "period_days": days,
        "updated_at": now.isoformat(),
        "statistics": daily_statistics(trends, "revenue"),
        "summary": {
            "total_revenue": round(float(revenue or 0), 2),
            "total_orders": int(total_orders or 0),
            "completed_orders": int(completed_orders or 0),
            "confirmed_orders": int(confirmed_orders or 0),
            "active_orders": int(active_orders or 0),
            "customers": int(customers or 0),
        },
        "revenue_trend": trends,
        "top_items": top_items[:3],
    }


@app.get("/admin/analytics")
async def get_admin_analytics(days: int = Query(default=30, ge=7, le=90), db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    if current_user.role != "admin":
        raise HTTPException(status_code=403, detail="Admin privileges required.")
    return await build_order_analytics(db, days)


@app.get("/admin/summary")
async def get_admin_summary(db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Small at-a-glance counts for the admin landing page."""
    if current_user.role != "admin":
        raise HTTPException(status_code=403, detail="Admin privileges required.")
    today_my = func.date(func.timezone("Asia/Kuala_Lumpur", func.now()))
    order_day = func.date(func.timezone("Asia/Kuala_Lumpur", Order.created_at))
    orders_today = (await db.execute(
        select(func.count(Order.id)).where(order_day == today_my, Order.status != "draft")
    )).scalar_one()
    live_orders = (await db.execute(
        select(func.count(Order.id)).where(Order.status.in_(["pending_verification", "pending", "preparing", "ready"]))
    )).scalar_one()
    refunds_needing_action = (await db.execute(
        select(func.count(RefundRequest.id)).where(
            RefundRequest.status.in_(["pending_admin_approval", "customer_confirmed", "disputed"]))
    )).scalar_one()
    active_vendors = (await db.execute(
        select(func.count(Merchant.id)).where(Merchant.is_active == True, Merchant.is_deleted == False)  # noqa: E712
    )).scalar_one()
    customers = (await db.execute(
        select(func.count(User.id)).where(User.role == "customer", User.is_deleted.is_(False))
    )).scalar_one()
    return {
        "orders_today": orders_today,
        "live_orders": live_orders,
        "refunds_needing_action": refunds_needing_action,
        "active_vendors": active_vendors,
        "customers": customers,
    }


@app.get("/admin/sdg")
async def get_admin_sdg(days: int = Query(default=30, ge=7, le=365), db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    """SDG-11 impact summary built from the per-order SDGMetric rows written on completion."""
    if current_user.role != "admin":
        raise HTTPException(status_code=403, detail="Admin privileges required.")
    since = datetime.now(timezone.utc) - timedelta(days=days)
    day = func.date(func.timezone("Asia/Kuala_Lumpur", SDGMetric.recorded_at))
    rows = (await db.execute(
        select(day, SDGMetric.metric_type, func.sum(SDGMetric.value))
        .where(SDGMetric.recorded_at >= since)
        .group_by(day, SDGMetric.metric_type)
        .order_by(day)
    )).all()
    totals = {"portions_sold": 0.0, "order_value": 0.0, "surplus_uptake": 0.0}
    daily: dict[str, dict] = {}
    for d, metric_type, value in rows:
        if metric_type not in totals:
            continue
        amount = float(value or 0)
        totals[metric_type] += amount
        entry = daily.setdefault(d.isoformat(), {"date": d.isoformat(), "portions_sold": 0.0, "order_value": 0.0, "surplus_uptake": 0.0})
        entry[metric_type] += amount
    # One portions_sold row is written per completed order, so this is the order count.
    completed_orders = (await db.execute(
        select(func.count(SDGMetric.id)).where(SDGMetric.recorded_at >= since, SDGMetric.metric_type == "portions_sold")
    )).scalar_one()
    surplus_orders = int(totals["surplus_uptake"])
    return {
        "days": days,
        "completed_orders": completed_orders,
        "portions_sold": int(totals["portions_sold"]),
        "order_value": round(totals["order_value"], 2),
        "surplus_orders": surplus_orders,
        "surplus_share_pct": round(100 * surplus_orders / completed_orders, 1) if completed_orders else 0.0,
        "daily": list(daily.values()),
    }


@app.get("/admin/food-planning/dataset.csv")
async def export_food_planning_dataset(days: int = Query(default=90, ge=7, le=180),
                                       db: AsyncSession = Depends(get_db),
                                       current_user: User = Depends(get_current_user)):
    """Admin-only, pseudonymous dish/day dataset; unknown availability is not a zero."""
    from customer_analytics import MYT, PAID
    if current_user.role != "admin":
        raise HTTPException(403, "Admin privileges required.")
    today = datetime.now(MYT).date()
    first = today - timedelta(days=days - 1)
    first_utc = datetime.combine(first, datetime.min.time(), MYT).astimezone(timezone.utc)
    end_utc = datetime.combine(today + timedelta(days=1), datetime.min.time(), MYT).astimezone(timezone.utc)
    slot_day = func.date(func.timezone("Asia/Kuala_Lumpur", PickupSlot.time_slot))
    offered_result = await db.execute(
        select(PickupSlot.merchant_id, slot_day, func.count(PickupSlot.id), func.sum(PickupSlot.max_capacity))
        .where(PickupSlot.time_slot >= first_utc, PickupSlot.time_slot < end_utc)
        .group_by(PickupSlot.merchant_id, slot_day)
    )
    offered = [(row[0], row[1], int(row[2]), int(row[3])) for row in offered_result]
    merchant_ids = {row[0] for row in offered}
    item_result = await db.execute(select(MenuItem.id, MenuItem.merchant_id, MenuItem.created_at)
                                   .where(MenuItem.merchant_id.in_(merchant_ids)))
    items_by_merchant = {}
    for item_id, merchant_id, created_at in item_result:
        items_by_merchant.setdefault(merchant_id, []).append(
            (item_id, created_at.astimezone(MYT).date() if created_at else first))
    sold_result = await db.execute(
        select(Order.merchant_id, slot_day, OrderItem.menu_item_id,
               func.sum(OrderItem.quantity), func.count(func.distinct(Order.id)))
        .select_from(PickupSlot).join(Order, Order.pickup_slot_id == PickupSlot.id)
        .join(OrderItem, OrderItem.order_id == Order.id)
        .where(PickupSlot.time_slot >= first_utc, PickupSlot.time_slot < end_utc,
               Order.status.in_(PAID))
        .group_by(Order.merchant_id, slot_day, OrderItem.menu_item_id)
    )
    sold = {(row[0], row[1], row[2]): (int(row[3]), int(row[4])) for row in sold_result}
    log_result = await db.execute(select(DailyFoodLog).where(DailyFoodLog.service_date >= first,
                                                                DailyFoodLog.service_date <= today))
    logs = {(row.merchant_id, row.service_date, row.menu_item_id): row
            for row in log_result.scalars().all()}
    stock_result = await db.execute(select(DailyItemStock).where(DailyItemStock.service_date >= first,
                                                                  DailyItemStock.service_date <= today))
    stock_limits = {(row.merchant_id, row.service_date, row.menu_item_id): row.total_portions
                    for row in stock_result.scalars().all()}

    def code(identifier: UUID) -> str:
        return hmac.new(os.environ["SECRET_KEY"].encode(), identifier.bytes,
                        hashlib.sha256).hexdigest()[:16]

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["merchant_code", "dish_code", "service_date_myt", "weekday",
                     "pickup_slot_count", "pickup_slot_capacity", "availability_evidence",
                     "merchant_reported_offered", "data_conflict",
                     "confirmed_portions", "confirmed_order_count", "prepared_portions",
                     "unsold_portions", "discarded_portions", "sold_out_reported",
                     "daily_portion_limit", "demand_censored"])
    for merchant_id, day, slot_count, capacity in sorted(offered, key=lambda row: (str(row[0]), row[1])):
        for item_id, created_day in items_by_merchant.get(merchant_id, []):
            if created_day > day:
                continue
            key = (merchant_id, day, item_id)
            log = logs.get(key)
            quantities = sold.get(key)
            cap = stock_limits.get(key)
            censored = bool((log and log.sold_out) or
                            (cap is not None and (quantities[0] if quantities else 0) >= cap))
            evidence = ("confirmed_sale" if quantities else
                        "merchant_confirmed_available" if log and log.was_offered is True else
                        "merchant_confirmed_unavailable" if log and log.was_offered is False else
                        "prepared_log" if log and log.prepared_portions > 0 else "unknown")
            observed = evidence in {"confirmed_sale", "merchant_confirmed_available", "prepared_log"}
            conflict = bool(log and log.was_offered is False and quantities)
            writer.writerow([code(merchant_id), code(item_id), day.isoformat(), day.weekday(),
                             slot_count, capacity, evidence,
                             log.was_offered if log and log.was_offered is not None else "", conflict,
                             quantities[0] if quantities else (0 if observed else ""),
                             quantities[1] if quantities else (0 if observed else ""),
                             log.prepared_portions if log else "", log.unsold_portions if log else "",
                             log.discarded_portions if log else "", log.sold_out if log else "",
                             cap if cap is not None else "", censored])
    return Response(content=output.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="sunway-food-planning-{today}.csv"',
                             "Cache-Control": "no-store"})


async def require_own_merchant(db: AsyncSession, current_user: User) -> Merchant:
    if current_user.role != "merchant":
        raise HTTPException(status_code=403, detail="Merchant privileges required.")
    result = await db.execute(select(Merchant).where(Merchant.user_id == current_user.id, Merchant.is_deleted.is_(False)))
    merchant = result.scalars().first()
    if not merchant:
        raise HTTPException(status_code=404, detail="No merchant profile found for this user.")
    return merchant


async def compute_food_planning(db: AsyncSession, merchant: Merchant) -> dict:
    """Shared by the merchant's own planning page and the admin campus-wide
    overview below -- one source of truth for the forecast, so the two views
    can never quietly disagree."""
    from customer_analytics import MYT, PAID
    from demand_planning import forecast_portions, trained_forecast, walk_forward_validation
    from anomaly_detection import detect_anomalies

    now_utc = datetime.now(timezone.utc)
    today = now_utc.astimezone(MYT).date()
    first = today - timedelta(days=180)
    baseline_start = today - timedelta(days=56)
    last = today + timedelta(days=7)
    first_utc = datetime.combine(first, datetime.min.time(), MYT).astimezone(timezone.utc)
    end_utc = datetime.combine(last + timedelta(days=1), datetime.min.time(), MYT).astimezone(timezone.utc)
    slot_day = func.date(func.timezone("Asia/Kuala_Lumpur", PickupSlot.time_slot))
    offered_result = await db.execute(
        select(slot_day).where(PickupSlot.merchant_id == merchant.id,
                               PickupSlot.time_slot >= first_utc, PickupSlot.time_slot < end_utc)
        .distinct().order_by(slot_day)
    )
    offered_days = [row[0] for row in offered_result]
    upcoming_result = await db.execute(
        select(slot_day).where(PickupSlot.merchant_id == merchant.id,
                               PickupSlot.time_slot >= now_utc, PickupSlot.time_slot < end_utc)
        .distinct().order_by(slot_day)
    )
    future_days = [row[0] for row in upcoming_result]
    sales_result = await db.execute(
        select(slot_day, OrderItem.menu_item_id, func.sum(OrderItem.quantity))
        .select_from(PickupSlot).join(Order, Order.pickup_slot_id == PickupSlot.id)
        .join(OrderItem, OrderItem.order_id == Order.id)
        .where(PickupSlot.merchant_id == merchant.id, PickupSlot.time_slot >= first_utc,
               PickupSlot.time_slot < end_utc, Order.status.in_(PAID))
        .group_by(slot_day, OrderItem.menu_item_id)
    )
    sold = {(row[0], row[1]): int(row[2]) for row in sales_result}
    items = (await db.execute(select(MenuItem).where(MenuItem.merchant_id == merchant.id,
                                                     MenuItem.approval_status == "approved")
                              .order_by(MenuItem.name))).scalars().all()
    availability_result = await db.execute(
        select(DailyFoodLog.menu_item_id, DailyFoodLog.service_date,
               DailyFoodLog.prepared_portions, DailyFoodLog.sold_out, DailyFoodLog.was_offered)
        .where(DailyFoodLog.merchant_id == merchant.id,
               DailyFoodLog.service_date >= first, DailyFoodLog.service_date < today)
    )
    historical_logs = {(row[0], row[1]): (row[2], row[3], row[4]) for row in availability_result}
    historical_stock_result = await db.execute(select(DailyItemStock).where(
        DailyItemStock.merchant_id == merchant.id,
        DailyItemStock.service_date >= first, DailyItemStock.service_date < today))
    historical_limits = {(row.menu_item_id, row.service_date): row.total_portions
                         for row in historical_stock_result.scalars().all()}
    history_days = [day for day in offered_days if day < today]

    def verified_offered(item_id: UUID, day: date) -> bool:
        prepared, _, offered = historical_logs.get((item_id, day), (0, False, None))
        return offered is True or (prepared > 0 and offered is not False)

    def uncensored(item_id: UUID, day: date) -> bool:
        _, sold_out, _ = historical_logs.get((item_id, day), (0, False, None))
        cap = historical_limits.get((item_id, day))
        return not sold_out and (cap is None or sold.get((day, item_id), 0) < cap)

    def trend_label(observed: list[int]) -> str:
        """A plain 'rising/falling/steady' read on the most recent matching days
        vs the ones before them -- just two averages compared, not a model
        output, so a merchant can double-check it against the raw numbers."""
        if len(observed) < 4:
            return "not_enough_data"
        split = len(observed) // 2
        earlier, later = observed[:split], observed[split:]
        earlier_avg, later_avg = sum(earlier) / len(earlier), sum(later) / len(later)
        if earlier_avg == 0:
            return "rising" if later_avg > 0 else "steady"
        change = (later_avg - earlier_avg) / earlier_avg
        return "rising" if change > 0.15 else "falling" if change < -0.15 else "steady"

    def describe_forecast(item_name: str, service_date: date, estimate: dict, trend: str,
                          method: str, model: dict, availability_verified: bool,
                          excluded_censored_days: int) -> str:
        """One or two plain-language sentences per dish/day -- the FYP's
        'storytelling' requirement -- built only from numbers already computed
        above (never a separate narrative model, nothing new to validate)."""
        weekday = service_date.strftime("%A")
        if estimate["expected"] is None:
            return f"Not enough verified history yet to estimate {item_name} for {weekday} ({service_date.isoformat()}) -- log a few more daily records first."
        parts = [f"Expect around {estimate['expected']:.0f} orders of {item_name} this {weekday} (plan for {estimate['low']}-{estimate['high']})."]
        if trend == "rising":
            parts.append("Demand for this dish has been trending up over recent weeks.")
        elif trend == "falling":
            parts.append("Demand for this dish has been trending down over recent weeks.")
        if method == "trained_model":
            parts.append(f"A weekday/trend model is used here -- it validated more accurately than a plain weekday average ({model['holdout_model_mae']} vs {model['holdout_baseline_mae']} portions of error on held-out days).")
        elif model["sample_days"] >= 70:
            # Matches demand_planning.trained_forecast's own minimum (see its
            # comment there for why it's 70, not 42) -- below that the model
            # isn't attempted at all, so saying it was "tried" would be wrong.
            parts.append("A trend model was tried but a plain weekday average was just as accurate, so that's what's used.")
        if excluded_censored_days:
            parts.append(f"{excluded_censored_days} sold-out day(s) were left out so they don't understate demand.")
        if not availability_verified:
            parts.append("Past availability for this dish isn't fully confirmed yet, so treat this as provisional.")
        elif estimate["confidence"] == "limited":
            parts.append("Still a small sample, so treat this as a rough guide.")
        return " ".join(parts)

    model_history = {}
    for item in items:
        created_date = item.created_at.astimezone(MYT).date() if item.created_at else first
        model_history[item.id] = [(day, sold.get((day, item.id), 0)) for day in history_days
                                  if day >= created_date and verified_offered(item.id, day)
                                  and uncensored(item.id, day)]

    # A simple, explainable anomaly feed -- same verified history already
    # built above, no extra queries. Deliberately a plain walk-forward z-score
    # against each dish's own past (demand_planning.py's hand-rolled stats
    # philosophy), not the trained model, so a flagged day is something a
    # merchant can sanity-check themselves rather than a second black box.
    recent_cutoff = today - timedelta(days=30)
    anomalies = []
    for item in items:
        for anomaly in detect_anomalies(model_history[item.id]):
            if date.fromisoformat(anomaly["date"]) < recent_cutoff:
                continue
            anomalies.append({**anomaly, "menu_item_id": str(item.id), "menu_item_name": item.name})
    anomalies.sort(key=lambda row: abs(row["z_score"]), reverse=True)
    anomalies = anomalies[:10]

    forecasts = []
    for service_date in future_days:
        for item in items:
            if not item.is_available:
                continue
            created_date = item.created_at.astimezone(MYT).date() if item.created_at else first
            matching_days = [day for day in history_days if day >= baseline_start and day.weekday() == service_date.weekday()
                             and day >= created_date]
            verified_days = [day for day in matching_days if verified_offered(item.id, day)]
            availability_verified = len(verified_days) >= 3
            candidate_days = verified_days if availability_verified else [day for day in matching_days
                              if historical_logs.get((item.id, day), (0, False, None))[2] is not False]
            training_days = [day for day in candidate_days if uncensored(item.id, day)]
            observed = [sold.get((day, item.id), 0) for day in training_days]
            estimate = forecast_portions(observed,
                                         sold.get((service_date, item.id), 0))
            model = trained_forecast(model_history[item.id],
                                     service_date, sold.get((service_date, item.id), 0))
            if model["selected"]:
                estimate.update({"expected": model["expected"], "low": model["low"],
                                 "high": model["high"], "confidence": "trained_model"})
            method = "trained_model" if model["selected"] else "weekday_baseline"
            trend = trend_label(observed)
            censored_count = len(candidate_days) - len(training_days)
            forecasts.append({"date": service_date.isoformat(), "menu_item_id": str(item.id),
                              "menu_item_name": item.name, "availability_verified": availability_verified,
                              "excluded_censored_days": censored_count,
                              "validation": walk_forward_validation(observed),
                              "prediction_method": method,
                              "trend": trend,
                              # Last few comparable days, plainly paired with their dates, so
                              # the trend claim above can be charted and sanity-checked at a
                              # glance instead of taken on faith.
                              "recent_series": [{"date": day.isoformat(), "portions": count}
                                                for day, count in zip(training_days, observed)][-8:],
                              "story": describe_forecast(item.name, service_date, estimate, trend, method,
                                                         model, availability_verified, censored_count),
                              "model_evaluation": model, **estimate})

    log_start = today - timedelta(days=30)
    log_rows = (await db.execute(select(DailyFoodLog, MenuItem.name)
                                 .join(MenuItem, MenuItem.id == DailyFoodLog.menu_item_id)
                                 .where(DailyFoodLog.merchant_id == merchant.id,
                                        DailyFoodLog.service_date >= log_start,
                                        DailyFoodLog.service_date <= today)
                                 .order_by(DailyFoodLog.service_date.desc(), MenuItem.name))).all()
    logs = [{"menu_item_id": str(log.menu_item_id), "menu_item_name": name,
             "service_date": log.service_date.isoformat(), "prepared_portions": log.prepared_portions,
             "unsold_portions": log.unsold_portions, "discarded_portions": log.discarded_portions,
             "sold_out": log.sold_out, "was_offered": log.was_offered,
             "updated_at": log.updated_at.isoformat() if log.updated_at else None}
            for log, name in log_rows]
    logged_keys = {(log.menu_item_id, log.service_date) for log, _ in log_rows}
    review_rows = [{"service_date": day.isoformat(), "menu_item_id": str(item.id),
                    "menu_item_name": item.name, "confirmed_portions": sold.get((day, item.id), 0)}
                   for day in reversed(history_days) if today - timedelta(days=14) <= day < today
                   for item in items if item.created_at is None or item.created_at.astimezone(MYT).date() <= day
                   if (item.id, day) not in logged_keys]
    review_rows.sort(key=lambda row: (row["confirmed_portions"] > 0, row["service_date"]), reverse=True)
    return {"updated_at": now_utc.isoformat(), "timezone": "Asia/Kuala_Lumpur",
            "method": "Same-weekday baseline across 8 weeks; a regularized weekday/trend model replaces it only after enough verified history and better chronological validation. Ranges are planning bands, not probability intervals.",
            "history_offered_days": len(history_days), "upcoming_slot_days": [day.isoformat() for day in future_days],
            "menu_items": [{"id": str(item.id), "name": item.name} for item in items],
            "forecasts": forecasts, "logs": logs, "anomalies": anomalies,
            "review_total": len(review_rows), "review_records": review_rows[:30],
            "measured": {"logged_days": len({log.service_date for log, _ in log_rows}),
                         "prepared_portions": sum(log.prepared_portions for log, _ in log_rows),
                         "unsold_portions": sum(log.unsold_portions for log, _ in log_rows),
                         "discarded_portions": sum(log.discarded_portions for log, _ in log_rows),
                         "sold_out_dish_days": sum(bool(log.sold_out) for log, _ in log_rows)}}


@app.get("/merchants/me/food-planning")
async def get_food_planning(db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Return merchant records, a weekday baseline and a validated model candidate."""
    merchant = await require_own_merchant(db, current_user)
    return await compute_food_planning(db, merchant)


async def build_campus_overview(db: AsyncSession) -> dict:
    """Campus-wide read on compute_food_planning() above -- the 'smarter
    food-demand forecasting' ML priority, at the level an admin actually
    plans at (the whole campus on a given day), not one stall.

    This sums and ranks the same per-merchant forecasts merchants already see
    on their own planning page -- no separate campus-level model, so the two
    views (and the assistant, which also calls this) can never quietly
    disagree with each other.
    """
    merchants = (await db.execute(select(Merchant).where(Merchant.is_deleted.is_(False),
                                                         Merchant.is_active == True))).scalars().all()

    demand_by_day: dict[str, dict] = {}
    trend_rows: list[dict] = []
    anomaly_rows: list[dict] = []
    campus_measured = {"logged_days": 0, "prepared_portions": 0, "unsold_portions": 0,
                       "discarded_portions": 0, "sold_out_dish_days": 0}
    merchants_included = 0
    for merchant in merchants:
        try:
            planning = await compute_food_planning(db, merchant)
        except Exception:
            # One merchant's planning data shouldn't take down the whole
            # campus view -- skip it and keep the rest of the overview useful.
            continue
        merchants_included += 1
        for key in campus_measured:
            campus_measured[key] += planning["measured"][key]
        for anomaly in planning["anomalies"]:
            anomaly_rows.append({**anomaly, "merchant_name": merchant.name})
        for row in planning["forecasts"]:
            if row["expected"] is None:
                continue
            bucket = demand_by_day.setdefault(row["date"], {"date": row["date"], "expected_portions": 0.0,
                                                             "low": 0, "high": 0, "dish_count": 0})
            bucket["expected_portions"] += row["expected"]
            bucket["low"] += row["low"]
            bucket["high"] += row["high"]
            bucket["dish_count"] += 1
            if row["trend"] in ("rising", "falling"):
                trend_rows.append({"merchant_name": merchant.name, "menu_item_name": row["menu_item_name"],
                                   "date": row["date"], "trend": row["trend"], "expected": row["expected"],
                                   "story": row["story"]})

    demand_by_day_list = sorted(demand_by_day.values(), key=lambda row: row["date"])
    for row in demand_by_day_list:
        row["expected_portions"] = round(row["expected_portions"], 1)
    trend_rows.sort(key=lambda row: row["expected"], reverse=True)
    anomaly_rows.sort(key=lambda row: abs(row["z_score"]), reverse=True)

    return {"updated_at": datetime.now(timezone.utc).isoformat(), "timezone": "Asia/Kuala_Lumpur",
            "method": "Sums the same per-merchant weekday-baseline / trend-model forecasts merchants see on their own planning page -- no separate campus-level model.",
            "merchants_included": merchants_included,
            "demand_by_day": demand_by_day_list,
            "anomalies": anomaly_rows[:15],
            "trending_up": [row for row in trend_rows if row["trend"] == "rising"][:10],
            "trending_down": [row for row in trend_rows if row["trend"] == "falling"][:10],
            "measured": campus_measured}


@app.get("/admin/food-planning/overview")
async def get_campus_food_planning_overview(db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    if current_user.role != "admin":
        raise HTTPException(status_code=403, detail="Admin privileges required.")
    return await build_campus_overview(db)


@app.get("/admin/customers/segments")
async def get_customer_segments(db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Unsupervised customer segmentation -- k-means over each customer's own
    standardized recency/frequency/spend (see customer_segmentation.py). A
    different ML paradigm than the regression behind food-demand forecasting
    or the plain counts behind recommendations: it groups customers by
    behaviour instead of predicting a number or ranking a list, so it rounds
    out the ML on this platform rather than duplicating it.
    """
    if current_user.role != "admin":
        raise HTTPException(status_code=403, detail="Admin privileges required.")
    from customer_analytics import MYT, PAID
    from customer_segmentation import segment_customers
    now = datetime.now(timezone.utc)
    today = now.astimezone(MYT).date()
    rows_result = await db.execute(
        select(User.id, User.name, User.email, func.max(Order.created_at).label("last_order"),
               func.count(Order.id).label("orders"), func.sum(Order.total_price).label("spent"))
        .join(Order, Order.customer_id == User.id)
        .where(User.role == "customer", User.is_deleted.is_(False), Order.status.in_(PAID))
        .group_by(User.id, User.name, User.email)
    )
    rows = []
    for row in rows_result.all():
        last_order = row.last_order
        if last_order.tzinfo is None:
            last_order = last_order.replace(tzinfo=timezone.utc)
        rows.append({"customer_id": row.id, "name": row.name, "email": row.email,
                    "last_order": last_order.astimezone(MYT).date(),
                    "orders": int(row.orders), "spent": float(row.spent)})
    return segment_customers(rows, today)


@app.get("/recommendations/frequently-bought-together/{item_id}")
async def get_frequently_bought_together(item_id: UUID, limit: int = 4, db: AsyncSession = Depends(get_db)):
    """Market-basket analysis (support/confidence/lift) over the last 180 days
    of paid orders -- see basket_analysis.py. A third distinct ML technique
    (association rules) alongside the regression behind food-demand
    forecasting and the clustering behind customer segmentation.
    """
    from customer_analytics import PAID
    from basket_analysis import pair_statistics
    since = datetime.now(timezone.utc) - timedelta(days=180)
    rows = (await db.execute(
        select(OrderItem.order_id, OrderItem.menu_item_id)
        .join(Order, Order.id == OrderItem.order_id)
        .where(Order.status.in_(PAID), Order.created_at >= since)
    )).all()
    result = pair_statistics([(row.order_id, row.menu_item_id) for row in rows], item_id, limit=limit)
    if result["pairs"]:
        ids = [UUID(pair["menu_item_id"]) for pair in result["pairs"]]
        items = (await db.execute(select(MenuItem).where(MenuItem.id.in_(ids), MenuItem.is_available == True))).scalars().all()
        by_id = {item.id: item for item in items}
        enriched = []
        for pair in result["pairs"]:
            item = by_id.get(UUID(pair["menu_item_id"]))
            if not item:
                continue  # sold out or removed since -- drop rather than suggest a dead item
            enriched.append({**pair, "name": item.name, "price": float(item.price),
                             "image_url": item.image_url, "merchant_id": str(item.merchant_id)})
        result["pairs"] = enriched
    return result


@app.post("/assistant/ask")
@limiter.limit("20/minute")
async def ask_assistant(request: Request, payload: AssistantQuestion, db: AsyncSession = Depends(get_db),
                       current_user: User = Depends(get_current_user)):
    """Answer grounded questions and save unresolved chats to private support threads."""
    from assistant import answer
    result = await answer(db, current_user, payload.message.strip(), payload.search_context)
    if result.get("needs_support"):
        if not payload.confirm_support:
            return {"reply": "I need help from the support team to resolve this. Would you like me to send your question and recent chat to an admin?", "action": None, "confirm_support_required": True}
        if not current_user or current_user.role not in ("customer", "merchant"):
            result["reply"] += " Please sign in as a customer or merchant to save this question for admin support."
            result["action"] = {"type": "link", "href": "/messages", "label": "Open support messages"}
            return result
        merchant = await _merchant_for(db, current_user) if current_user.role == "merchant" else None
        if current_user.role == "merchant" and not merchant:
            raise HTTPException(404, "Merchant profile unavailable; could not save the support request.")
        conversation = await messaging.get_or_create_support_conversation(db, current_user, current_user.role, merchant)
        transcript = "Assistant support handoff (conversation supplied by the user’s browser):\n" + payload.transcript + "\nCurrent question: " + payload.message
        for offset in range(0, len(transcript), messaging.MAX_MESSAGE_LENGTH):
            chunk = transcript[offset:offset + messaging.MAX_MESSAGE_LENGTH].strip()
            if chunk:
                await messaging.post_message(db, conversation, current_user, current_user.role, chunk)
        await db.commit()
        result["reply"] = "I’ve saved your question and recent chat in your support messages for an admin to review. You can continue there; a reply may take some time."
        result["action"] = {"type": "link", "href": "/messages", "label": "View support conversation"}
    return result


async def _merchant_for(db: AsyncSession, user: User) -> Optional[Merchant]:
    """Like require_own_merchant, but returns None instead of raising -- for
    endpoints where the caller could be a customer, merchant or admin and the
    merchant lookup is just one input to a permission check, not the whole
    point of the request."""
    if user.role != "merchant":
        return None
    result = await db.execute(select(Merchant).where(Merchant.user_id == user.id, Merchant.is_deleted.is_(False)))
    return result.scalars().first()


@app.post("/conversations/order/{order_id}")
async def open_order_conversation(order_id: UUID, db: AsyncSession = Depends(get_db),
                                  current_user: User = Depends(get_current_user)):
    """Opens (or returns the existing) thread for one order, shared by that
    order's customer and merchant. Always anchored to a real order either
    side already has a stake in -- never a way to pick an arbitrary customer
    or merchant to message."""
    order = (await db.execute(select(Order).where(Order.id == order_id))).scalars().first()
    if not order:
        raise HTTPException(status_code=404, detail="Order not found.")
    own_merchant = await _merchant_for(db, current_user)
    allowed = order.customer_id == current_user.id or (own_merchant and own_merchant.id == order.merchant_id)
    if not allowed:
        raise HTTPException(status_code=404, detail="Order not found.")
    conversation = await messaging.get_or_create_order_conversation(db, order)
    await db.commit()
    await db.refresh(conversation)
    messages = await messaging.list_messages(db, conversation)
    merchant = await db.get(Merchant, conversation.merchant_id)
    return {"conversation": messaging._conversation_dict(
        conversation, customer_name=current_user.name if order.customer_id == current_user.id else None,
        merchant_name=merchant.name if merchant else None, order_number=order.order_number), "messages": messages}


@app.post("/conversations/support")
async def open_support_conversation(db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Opens (or returns) this account's own 'talk to admin' thread. Always
    available, regardless of any specific order -- a general problem/question
    channel for a customer or merchant."""
    if current_user.role not in ("customer", "merchant"):
        raise HTTPException(status_code=403, detail="Sign in as a customer or merchant to contact support this way.")
    merchant = await _merchant_for(db, current_user) if current_user.role == "merchant" else None
    if current_user.role == "merchant" and not merchant:
        raise HTTPException(status_code=404, detail="No merchant profile found for this account.")
    conversation = await messaging.get_or_create_support_conversation(db, current_user, current_user.role, merchant)
    await db.commit()
    await db.refresh(conversation)
    messages = await messaging.list_messages(db, conversation)
    return {"conversation": messaging._conversation_dict(
        conversation, customer_name=current_user.name if current_user.role == "customer" else None,
        merchant_name=merchant.name if merchant else None, order_number=None), "messages": messages}


@app.get("/conversations")
async def list_my_conversations(db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Every thread this account is a party to -- order threads plus its own
    support thread. Not for admin: see /admin/conversations for oversight."""
    if current_user.role == "customer":
        return await messaging.list_for_customer(db, current_user)
    if current_user.role == "merchant":
        merchant = await require_own_merchant(db, current_user)
        return await messaging.list_for_merchant(db, merchant)
    raise HTTPException(status_code=403, detail="Sign in as a customer or merchant to view your conversations.")


@app.get("/conversations/unread-count")
async def my_unread_conversation_count(db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Badge count for the customer/merchant nav -- how many of this
    account's own threads have an unseen message."""
    if current_user.role == "customer":
        return {"unread": await messaging.count_unread_for_customer(db, current_user)}
    if current_user.role == "merchant":
        merchant = await require_own_merchant(db, current_user)
        return {"unread": await messaging.count_unread_for_merchant(db, merchant)}
    raise HTTPException(status_code=403, detail="Sign in as a customer or merchant to view your conversations.")


@app.get("/conversations/{conversation_id}/messages")
async def get_conversation_messages(conversation_id: UUID, db: AsyncSession = Depends(get_db),
                                    current_user: User = Depends(get_current_user)):
    conversation = await messaging.get_conversation(db, conversation_id)
    if not conversation:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    own_merchant = await _merchant_for(db, current_user)
    role = messaging.participant_role(conversation, current_user, own_merchant)
    if role is None:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    messages = await messaging.list_messages(db, conversation)
    customer_name = (await db.get(User, conversation.customer_id)).name if conversation.customer_id else None
    merchant_obj = await db.get(Merchant, conversation.merchant_id) if conversation.merchant_id else None
    order_number = None
    if conversation.order_id:
        order = await db.get(Order, conversation.order_id)
        order_number = order.order_number if order else None
    # Opening a thread is how a side "reads" it -- bump their marker so the
    # unread badge clears without a separate explicit mark-as-read call.
    await messaging.mark_read(db, conversation, role)
    await db.commit()
    return {"conversation": messaging._conversation_dict(
        conversation, customer_name=customer_name, merchant_name=merchant_obj.name if merchant_obj else None,
        order_number=order_number), "messages": messages, "viewer_role": role, "can_reply": messaging.can_post(conversation, role)}


@app.post("/conversations/{conversation_id}/messages")
async def send_conversation_message(conversation_id: UUID, payload: ConversationMessageInput,
                                    db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    conversation = await messaging.get_conversation(db, conversation_id)
    if not conversation:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    own_merchant = await _merchant_for(db, current_user)
    role = messaging.participant_role(conversation, current_user, own_merchant)
    if role is None:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    if not messaging.can_post(conversation, role):
        detail = "This conversation was closed by an admin." if conversation.status == "closed" else "You can't send messages in this conversation."
        raise HTTPException(status_code=403, detail=detail)
    message = await messaging.post_message(db, conversation, current_user, role, payload.message)
    await db.commit()
    return messaging._message_dict(message)


@app.get("/admin/conversations")
async def admin_list_conversations(current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """Read-only oversight of every conversation on the platform -- admin
    never posts into a customer<->merchant thread (see messaging.py)."""
    if current_user.role != "admin":
        raise HTTPException(status_code=403, detail="Admin privileges required.")
    return await messaging.list_for_admin(db)


@app.get("/admin/conversations/unread-count")
async def admin_unread_conversation_count(current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """Badge count for the admin nav -- shared across every admin account,
    same as the admin read marker itself (a team inbox, not a per-admin one)."""
    if current_user.role != "admin":
        raise HTTPException(status_code=403, detail="Admin privileges required.")
    return {"unread": await messaging.count_unread_for_admin(db)}


@app.post("/admin/conversations/{conversation_id}/status")
async def admin_set_conversation_status(conversation_id: UUID, payload: ConversationStatusInput,
                                        current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """Flag/close a conversation that's being misused, or reopen one. Admin
    still never posts a message into it -- this is the extent of oversight."""
    if current_user.role != "admin":
        raise HTTPException(status_code=403, detail="Admin privileges required.")
    conversation = await messaging.get_conversation(db, conversation_id)
    if not conversation:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    await messaging.set_conversation_status(db, conversation, payload.status, current_user, payload.reason)
    await log_admin_action(
        db, current_user, action="conversation.status", target_type="conversation", target_id=conversation.id,
        summary=f"{'Closed' if payload.status == 'closed' else 'Reopened'} a conversation" + (f": {payload.reason}" if payload.reason else ""),
        details={"status": payload.status, "reason": payload.reason},
    )
    await db.commit()
    return {"id": str(conversation.id), "status": conversation.status, "flag_reason": conversation.flag_reason}


@app.put("/merchants/me/food-planning/{menu_item_id}")
async def save_daily_food_log(menu_item_id: UUID, payload: DailyFoodLogInput,
                              db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    from customer_analytics import MYT, PAID
    merchant = await require_own_merchant(db, current_user)
    today = datetime.now(MYT).date()
    if not today - timedelta(days=90) <= payload.service_date <= today:
        raise HTTPException(422, "Choose today or a day within the last 90 days.")
    if payload.unsold_portions + payload.discarded_portions > payload.prepared_portions:
        raise HTTPException(422, "Unsold and discarded portions cannot exceed prepared portions.")
    if not payload.was_offered and (payload.prepared_portions or payload.unsold_portions
                                    or payload.discarded_portions or payload.sold_out):
        raise HTTPException(422, "A dish marked not offered cannot have prepared, leftover or discarded portions.")
    item = await db.get(MenuItem, menu_item_id)
    if not item or item.merchant_id != merchant.id:
        raise HTTPException(404, "Menu item not found for your stall.")
    # Lock the unique key's merchant row so simultaneous submissions cannot create duplicates.
    await db.execute(select(Merchant.id).where(Merchant.id == merchant.id).with_for_update())
    if not payload.was_offered:
        sold_count = (await db.execute(select(func.coalesce(func.sum(OrderItem.quantity), 0))
                                       .select_from(OrderItem).join(Order, Order.id == OrderItem.order_id)
                                       .where(Order.merchant_id == merchant.id,
                                              Order.pickup_service_date == payload.service_date,
                                              Order.status.in_(PAID),
                                              OrderItem.menu_item_id == menu_item_id))).scalar_one()
        if sold_count:
            raise HTTPException(409, "This dish has confirmed orders for that day; it cannot be marked not offered.")
    row = (await db.execute(select(DailyFoodLog).where(
        DailyFoodLog.merchant_id == merchant.id, DailyFoodLog.menu_item_id == menu_item_id,
        DailyFoodLog.service_date == payload.service_date))).scalars().first()
    if row is None:
        row = DailyFoodLog(merchant_id=merchant.id, menu_item_id=menu_item_id,
                           service_date=payload.service_date)
        db.add(row)
    row.prepared_portions = payload.prepared_portions
    row.was_offered = payload.was_offered
    row.unsold_portions = payload.unsold_portions
    row.discarded_portions = payload.discarded_portions
    row.sold_out = payload.sold_out
    row.updated_at = datetime.now(timezone.utc)
    await db.commit()
    return {"message": "Daily food record saved.", "service_date": payload.service_date.isoformat()}


@app.get("/merchants/me/analytics")
async def get_merchant_analytics(days: int = Query(default=30, ge=7, le=90), db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    if current_user.role != "merchant":
        raise HTTPException(status_code=403, detail="Merchant privileges required.")
    merchant_result = await db.execute(select(Merchant).where(Merchant.user_id == current_user.id))
    merchant = merchant_result.scalars().first()
    if not merchant:
        raise HTTPException(status_code=404, detail="No merchant profile found for this user.")
    return await build_order_analytics(db, days, merchant.id)


@app.get("/users/me/analytics")
async def get_customer_analytics(days: int = Query(default=30, ge=7, le=90), db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    if current_user.role != "customer":
        raise HTTPException(status_code=403, detail="Customer privileges required.")
    from customer_analytics import build_customer_analytics
    return await build_customer_analytics(db, current_user.id, days)


@app.post("/merchants")
async def create_merchant(merchant_data: MerchantCreate, db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    if current_user.role != "admin":
        raise HTTPException(status_code=403, detail="Admin privileges required.")
    user_check = await db.get(User, merchant_data.user_id)
    if not user_check:
        raise HTTPException(status_code=404, detail="Associated User ID not found.")

    new_merchant = Merchant(
        user_id=merchant_data.user_id,
        name=merchant_data.name,
        description=merchant_data.description,
        location=merchant_data.location
    )
    db.add(new_merchant)
    await db.flush()
    await log_admin_action(
        db, current_user, "merchant.create",
        f"Created stall '{new_merchant.name}'",
        target_type="merchant", target_id=new_merchant.id, target_label=new_merchant.name,
    )
    await db.commit()
    await db.refresh(new_merchant)
    return new_merchant


# Merchant IDs are safe public shop identifiers. The frontend needs them to
# fetch that shop's menu and pickup slots; the internal `user_id` remains hidden.
def shop_is_public(merchant):
    return bool(merchant and merchant.is_active is not False and not merchant.is_preview and not merchant.is_deleted)


async def require_shop_access(db, merchant_id, authorization=None):
    merchant = await db.get(Merchant, merchant_id)
    if shop_is_public(merchant):
        return merchant
    if merchant and authorization and authorization.startswith("Bearer "):
        user = await get_current_user(authorization[7:], db)
        if user.role == "admin" or (user.role == "merchant" and user.id == merchant.user_id):
            return merchant
    raise HTTPException(404, "Merchant not found.")


@app.get("/merchants", response_model=List[MerchantPublic])
async def list_merchants(db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(Merchant)
        .where(Merchant.is_active.is_not(False))
        .where(Merchant.name != "--")
        .where(Merchant.name != "")
        .where(Merchant.is_preview.is_not(True))
        .where(Merchant.is_deleted.is_not(True))
    )
    merchants = result.scalars().all()
    return [MerchantPublic.model_validate(m) for m in merchants]


# Keep this static route above /merchants/{merchant_id}; FastAPI resolves
# routes in declaration order and would otherwise parse "sorted" as a UUID.
@app.get("/merchants/sorted", response_model=List[MerchantPublic])
async def list_merchants_sorted(db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(Merchant)
        .where(Merchant.is_active.is_not(False))
        .where(Merchant.name != "--")
        .where(Merchant.name != "")
        .where(Merchant.is_preview.is_not(True))
        .where(Merchant.is_deleted.is_not(True))
        .order_by(Merchant.display_order.asc().nulls_last(), Merchant.name)
    )
    merchants = result.scalars().all()
    return [MerchantPublic.model_validate(m) for m in merchants]


# Public detail likewise needs the shop ID while excluding the owner user ID.
@app.get("/merchants/{merchant_id}", response_model=MerchantPublic)
async def get_merchant_details(merchant_id: UUID, db: AsyncSession = Depends(get_db), authorization: str | None = Header(default=None)):
    merchant = await require_shop_access(db, merchant_id, authorization)
    public = MerchantPublic.model_validate(merchant)
    if merchant.pickup_schedule:
        public.operating_hours = merchant.pickup_schedule
    return public


@app.post("/merchants/{merchant_id}/items")
async def create_menu_item(
    merchant_id: UUID, 
    item_data: MenuItemCreate, 
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    merchant = await db.get(Merchant, merchant_id)
    if not merchant:
        raise HTTPException(status_code=404, detail="Merchant not found.")
    
    if current_user.role != "admin" and (current_user.role != "merchant" or merchant.user_id != current_user.id):
        raise HTTPException(status_code=403, detail="Access denied. You do not own this merchant account.")

    new_item = MenuItem(
        merchant_id=merchant_id,
        name=item_data.name,
        description=item_data.description,
        price=item_data.price,
        image_url=validate_menu_image_url(item_data.image_url),
        is_available=item_data.is_available
    )
    db.add(new_item)
    try:
        await db.commit()
        await db.refresh(new_item)
        return new_item
    except Exception as e:
        await db.rollback()
        logger.exception("Database error creating menu item")
        raise HTTPException(status_code=400, detail="Something went wrong. Please try again.")


@app.put("/merchants/items/{item_id}")
async def update_menu_item(
    item_id: UUID, 
    item_data: MenuItemCreate, 
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    item = await db.get(MenuItem, item_id)
    if not item:
        raise HTTPException(status_code=404, detail="Menu item not found.")
    
    merchant = await db.get(Merchant, item.merchant_id)
    if current_user.role != "admin" and (current_user.role != "merchant" or merchant.user_id != current_user.id):
        raise HTTPException(status_code=403, detail="Access denied.")

    item.name = item_data.name
    item.description = item_data.description
    item.price = item_data.price
    item.image_url = validate_menu_image_url(item_data.image_url)
    item.is_available = item_data.is_available

    try:
        await db.commit()
        await db.refresh(item)
        return item
    except Exception as e:
        await db.rollback()
        logger.exception("Database error updating menu item")
        raise HTTPException(status_code=400, detail="Something went wrong. Please try again.")


@app.delete("/merchants/items/{item_id}")
async def delete_menu_item(
    item_id: UUID, 
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    item = await db.get(MenuItem, item_id)
    if not item:
        raise HTTPException(status_code=404, detail="Menu item not found.")
    
    merchant = await db.get(Merchant, item.merchant_id)
    if current_user.role != "admin" and (current_user.role != "merchant" or merchant.user_id != current_user.id):
        raise HTTPException(status_code=403, detail="Access denied.")

    used = (await db.execute(select(func.count(OrderItem.id)).where(OrderItem.menu_item_id == item.id))).scalar_one()
    has_planning_history = (await db.execute(select(func.count(DailyFoodLog.id)).where(DailyFoodLog.menu_item_id == item.id))).scalar_one()
    has_stock_limit = (await db.execute(select(func.count(DailyItemStock.id)).where(DailyItemStock.menu_item_id == item.id))).scalar_one()
    has_surplus_offer = (await db.execute(select(func.count(SurplusOffer.id)).where(SurplusOffer.menu_item_id == item.id))).scalar_one()
    has_promotion = (await db.execute(select(Promotion.id).where(Promotion.menu_item_id == item.id).limit(1))).first()
    if used or has_promotion or has_planning_history or has_stock_limit or has_surplus_offer:
        # Preserve order receipts, planning observations and daily caps.
        item.is_available = False
        await db.commit()
        return {"message": "This item has order or planning records, so it was hidden instead of deleted.", "hidden": True}
    try:
        await db.delete(item)
        await db.commit()
        return {"message": "Menu item deleted successfully"}
    except Exception as e:
        await db.rollback()
        logger.exception("Database error deleting menu item")
        raise HTTPException(status_code=400, detail="Something went wrong. Please try again.")


async def sync_automatic_pickup_slots(db: AsyncSession, merchant: Merchant, now: datetime) -> None:
    """Keep a rolling week of bookable rows under the merchant transaction lock."""
    if not merchant.pickup_schedule:
        return
    schedule = PickupSchedule.model_validate(merchant.pickup_schedule)
    horizon = datetime.combine(now.astimezone(PICKUP_MYT).date() + timedelta(days=7),
                               datetime.min.time(), PICKUP_MYT).astimezone(timezone.utc)
    existing = (await db.execute(select(PickupSlot).where(
        PickupSlot.merchant_id == merchant.id,
        PickupSlot.time_slot >= now,
        PickupSlot.time_slot < horizon,
    ).with_for_update())).scalars().all()
    desired = set(candidate_times(schedule, now))
    occupied = {slot.time_slot.astimezone(timezone.utc) for slot in existing}
    for slot in existing:
        if slot.is_automatic:
            active = slot.time_slot.astimezone(timezone.utc) in desired
            slot.is_bookable = active
            if active:
                slot.max_capacity = max(slot.current_bookings, schedule.max_capacity)
    for when in desired - occupied:
        db.add(PickupSlot(merchant_id=merchant.id, time_slot=when,
                          max_capacity=schedule.max_capacity, current_bookings=0,
                          is_automatic=True, is_bookable=True))
    merchant.pickup_schedule_synced_on = now.astimezone(PICKUP_MYT).date()


async def prune_old_automatic_pickup_slots(db: AsyncSession, merchant_id: UUID, now: datetime) -> int:
    """Remove a bounded batch of old, unused generated rows without touching order history."""
    cutoff_day = now.astimezone(PICKUP_MYT).date() - timedelta(days=181)
    cutoff = datetime.combine(cutoff_day, datetime.min.time(), PICKUP_MYT).astimezone(timezone.utc)
    no_orders = ~select(Order.id).where(Order.pickup_slot_id == PickupSlot.id).exists()
    no_offers = ~select(SurplusOffer.id).where(SurplusOffer.pickup_slot_id == PickupSlot.id).exists()
    eligible = (
        PickupSlot.merchant_id == merchant_id,
        PickupSlot.is_automatic.is_(True),
        PickupSlot.time_slot < cutoff,
        PickupSlot.current_bookings == 0,
        no_orders,
        no_offers,
    )
    ids = (await db.execute(select(PickupSlot.id).where(*eligible)
                            .order_by(PickupSlot.time_slot).limit(1000)
                            .with_for_update(skip_locked=True))).scalars().all()
    if not ids:
        return 0
    result = await db.execute(delete(PickupSlot).where(PickupSlot.id.in_(ids), *eligible)
                              .execution_options(synchronize_session=False))
    return result.rowcount


@app.get("/merchants/me/pickup-schedule")
async def get_pickup_schedule(db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    merchant = await require_own_merchant(db, current_user)
    return merchant.pickup_schedule or default_schedule()


@app.get("/merchants/me/pickup-demand")
async def get_pickup_demand(db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Observed pickup demand, for planning only; merchants choose their own capacity."""
    from customer_analytics import PAID

    merchant = await require_own_merchant(db, current_user)
    cutoff = datetime.now(timezone.utc) - timedelta(days=28)
    rows = (await db.execute(select(PickupSlot.time_slot).join(Order, Order.pickup_slot_id == PickupSlot.id)
        .where(Order.merchant_id == merchant.id, Order.status.in_(PAID),
               PickupSlot.time_slot >= cutoff)
        .order_by(PickupSlot.time_slot.desc()).limit(5000))).scalars().all()
    buckets: dict[tuple[int, int], dict] = {}
    for when in rows:
        local = when.astimezone(PICKUP_MYT)
        key = (local.weekday(), local.hour)
        bucket = buckets.setdefault(key, {"orders": 0, "dates": set()})
        bucket["orders"] += 1
        bucket["dates"].add(local.date())
    busiest = sorted(buckets.items(), key=lambda pair: pair[1]["orders"], reverse=True)[:3]
    return {"period_days": 28, "confirmed_orders": len(rows), "enough_history": len(rows) >= 10,
            "busiest_hours": [{"weekday": weekday, "hour": hour,
                               "orders": data["orders"], "observed_days": len(data["dates"])}
                              for (weekday, hour), data in busiest] if len(rows) >= 10 else []}


@app.put("/merchants/me/pickup-schedule")
async def put_pickup_schedule(payload: PickupSchedule, db: AsyncSession = Depends(get_db),
                              current_user: User = Depends(get_current_user)):
    merchant = await require_own_merchant(db, current_user)
    # Serialize with checkout and manual slot creation.
    merchant = (await db.execute(select(Merchant).where(Merchant.id == merchant.id).with_for_update())).scalars().one()
    merchant.pickup_schedule = payload.model_dump(mode="json")
    now = datetime.now(timezone.utc)
    await sync_automatic_pickup_slots(db, merchant, now)
    await prune_old_automatic_pickup_slots(db, merchant.id, now)
    await db.commit()
    return merchant.pickup_schedule


@app.post("/merchants/{merchant_id}/pickup-slots")
async def create_pickup_slot(
    merchant_id: UUID, 
    slot_data: PickupSlotCreate, 
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    merchant = (await db.execute(select(Merchant).where(Merchant.id == merchant_id).with_for_update())).scalars().first()
    if not merchant:
        raise HTTPException(status_code=404, detail="Merchant not found.")

    if current_user.role != "admin" and (current_user.role != "merchant" or merchant.user_id != current_user.id):
        raise HTTPException(status_code=403, detail="Access denied.")

    when = as_malaysia_time(slot_data.time_slot)
    if when < datetime.now(timezone.utc):
        raise HTTPException(status_code=400, detail="Pickup time must be in the future.")
    if getattr(merchant, "pickup_schedule", None) and is_closed(PickupSchedule.model_validate(merchant.pickup_schedule), when):
        raise HTTPException(status_code=400, detail="This date is marked closed in your pickup schedule.")
    existing = (await db.execute(select(PickupSlot).where(
        PickupSlot.merchant_id == merchant_id, PickupSlot.time_slot == when
    ))).scalars().first()
    if existing:
        return existing
    new_slot = PickupSlot(
        merchant_id=merchant_id,
        time_slot=when,
        max_capacity=slot_data.max_capacity
    )
    db.add(new_slot)
    try:
        await db.commit()
        await db.refresh(new_slot)
        return new_slot
    except Exception as e:
        await db.rollback()
        logger.exception("Database error creating pickup slot")
        raise HTTPException(status_code=400, detail="Something went wrong. Please try again.")


@app.post("/merchants/{merchant_id}/pickup-slots/batch")
async def create_pickup_slots_batch(
    merchant_id: UUID,
    payload: PickupSlotBatchCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    # Serialize slot creation per merchant, including retries and single-slot creation.
    merchant = (await db.execute(select(Merchant).where(Merchant.id == merchant_id).with_for_update())).scalars().first()
    if not merchant:
        raise HTTPException(status_code=404, detail="Merchant not found.")
    if current_user.role != "admin" and (current_user.role != "merchant" or merchant.user_id != current_user.id):
        raise HTTPException(status_code=403, detail="Access denied.")
    times = [as_malaysia_time(slot.time_slot) for slot in payload.slots]
    if any(when <= datetime.now(timezone.utc) for when in times):
        raise HTTPException(status_code=400, detail="All pickup times must be in the future. Refresh your preview.")
    if getattr(merchant, "pickup_schedule", None):
        schedule = PickupSchedule.model_validate(merchant.pickup_schedule)
        if any(is_closed(schedule, when) for when in times):
            raise HTTPException(status_code=400, detail="One or more dates are marked closed in your pickup schedule.")
    existing = set((await db.execute(select(PickupSlot.time_slot).where(
        PickupSlot.merchant_id == merchant_id, PickupSlot.time_slot.in_(times)
    ))).scalars().all())
    created = 0
    for slot, when in zip(payload.slots, times):
        if when in existing:
            continue
        db.add(PickupSlot(merchant_id=merchant_id, time_slot=when,
                          max_capacity=slot.max_capacity, current_bookings=0))
        existing.add(when)
        created += 1
    try:
        await db.commit()
    except Exception:
        await db.rollback()
        logger.exception("Could not create pickup slot batch")
        raise HTTPException(status_code=500, detail="Could not create the slots. Please retry.")
    return {"created": created, "skipped": len(payload.slots) - created}


@app.get("/merchants/{merchant_id}/pickup-slots")
async def list_pickup_slots(merchant_id: UUID, from_date: date | None = None,
                            db: AsyncSession = Depends(get_db), authorization: str | None = Header(default=None)):
    merchant = await require_shop_access(db, merchant_id, authorization)
    await expire_stale_drafts(db)
    today = datetime.now(PICKUP_MYT).date()
    if merchant.pickup_schedule and merchant.pickup_schedule_synced_on != today:
        merchant = (await db.execute(select(Merchant).where(Merchant.id == merchant_id).with_for_update())).scalars().one()
        if merchant.pickup_schedule_synced_on != today:
            now = datetime.now(timezone.utc)
            await sync_automatic_pickup_slots(db, merchant, now)
            await prune_old_automatic_pickup_slots(db, merchant.id, now)
            await db.commit()
    if from_date and from_date < today - timedelta(days=90):
        raise HTTPException(status_code=400, detail="Pickup slot history is available for the last 90 days.")
    first_day = from_date or (today - timedelta(days=8))
    cutoff = datetime.combine(first_day, datetime.min.time(), PICKUP_MYT).astimezone(timezone.utc)
    result = await db.execute(select(PickupSlot).where(PickupSlot.merchant_id == merchant_id,
                                                      PickupSlot.time_slot >= cutoff).order_by(PickupSlot.time_slot))
    schedule = PickupSchedule.model_validate(merchant.pickup_schedule) if merchant.pickup_schedule else None
    current_auto_times = set(candidate_times(schedule, datetime.now(timezone.utc))) if schedule else set()
    return [{"id": slot.id, "merchant_id": slot.merchant_id, "time_slot": slot.time_slot,
             "max_capacity": slot.max_capacity, "current_bookings": slot.current_bookings,
             "is_automatic": slot.is_automatic,
             "is_bookable": slot.is_bookable and not (schedule and is_closed(schedule, slot.time_slot))
                            and (not slot.is_automatic or slot.time_slot.astimezone(timezone.utc) in current_auto_times)}
            for slot in result.scalars().all()]


@app.delete("/merchants/pickup-slots/{slot_id}")
async def delete_pickup_slot(
    slot_id: UUID, 
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    slot = await db.get(PickupSlot, slot_id)
    if not slot:
        raise HTTPException(status_code=404, detail="Pickup slot not found.")
    
    merchant = await db.get(Merchant, slot.merchant_id)
    if not merchant:
        raise HTTPException(status_code=404, detail="Merchant not found.")
    if current_user.role != "admin" and (current_user.role != "merchant" or merchant.user_id != current_user.id):
        raise HTTPException(status_code=403, detail="Access denied.")
    if getattr(slot, "is_automatic", False):
        raise HTTPException(status_code=400, detail="Edit your weekly schedule or close the date to remove automatic times.")

    # Expire abandoned drafts before deciding whether this slot is still in use.
    await expire_stale_drafts(db)
    active_orders = (await db.execute(
        select(func.count(Order.id)).where(
            Order.pickup_slot_id == slot.id,
            Order.status.notin_(TERMINAL_ORDER_STATUSES),
        )
    )).scalar_one()
    if active_orders:
        raise HTTPException(
            status_code=400,
            detail="This pickup slot still has active orders. Complete or reject them before deleting it.",
        )
    try:
        # Completed/cancelled orders stay in history, but no longer need to hold
        # a foreign-key reference to a schedule entry the merchant is removing.
        linked_orders = await db.execute(select(Order).where(Order.pickup_slot_id == slot_id))
        for order in linked_orders.scalars().all():
            order.pickup_slot_id = None
        await db.flush()
        await db.delete(slot)
        await db.commit()
        return {"message": "Pickup slot deleted successfully. Completed order history was preserved."}
    except Exception as e:
        await db.rollback()
        logger.exception("Database error deleting pickup slot")
        raise HTTPException(status_code=400, detail="Something went wrong. Please try again.")


@app.get("/merchants/{merchant_id}/items")
async def list_menu_items(merchant_id: UUID, db: AsyncSession = Depends(get_db), authorization: str | None = Header(default=None)):
    await require_shop_access(db, merchant_id, authorization)
    result = await db.execute(select(MenuItem).where(MenuItem.merchant_id == merchant_id))
    items = result.scalars().all()
    offers = await active_promotions(db, merchant_id)
    return [public_menu_item(item, offers.get(item.id)) for item in items]


STOCK_RESERVATION_STATUSES = ("draft", "pending_verification", "pending", "preparing", "ready", "completed")


def stock_day_bounds(service_date: date) -> tuple[datetime, datetime]:
    start = datetime.combine(service_date, datetime.min.time(), MALAYSIA_TZ).astimezone(timezone.utc)
    return start, start + timedelta(days=1)


async def reserved_item_quantities(db: AsyncSession, merchant_id: UUID, service_date: date,
                                   item_ids: list[UUID]) -> dict[UUID, int]:
    if not item_ids:
        return {}
    start, end = stock_day_bounds(service_date)
    result = await db.execute(
        select(OrderItem.menu_item_id, func.sum(OrderItem.quantity))
        .join(Order, Order.id == OrderItem.order_id)
        .outerjoin(PickupSlot, PickupSlot.id == Order.pickup_slot_id)
        .where(Order.merchant_id == merchant_id, Order.status.in_(STOCK_RESERVATION_STATUSES),
               or_(Order.pickup_service_date == service_date,
                   and_(Order.pickup_service_date.is_(None),
                        PickupSlot.time_slot >= start, PickupSlot.time_slot < end)),
               OrderItem.menu_item_id.in_(item_ids))
        .group_by(OrderItem.menu_item_id)
    )
    return {row[0]: int(row[1]) for row in result}


@app.get("/merchants/{merchant_id}/stock")
async def get_daily_stock(merchant_id: UUID, service_date: date = Query(...),
                          db: AsyncSession = Depends(get_db), authorization: str | None = Header(default=None)):
    await require_shop_access(db, merchant_id, authorization)
    await expire_stale_drafts(db)
    rows = (await db.execute(select(DailyItemStock).where(
        DailyItemStock.merchant_id == merchant_id,
        DailyItemStock.service_date == service_date))).scalars().all()
    reserved = await reserved_item_quantities(db, merchant_id, service_date,
                                               [row.menu_item_id for row in rows])
    return [{"menu_item_id": str(row.menu_item_id), "service_date": service_date.isoformat(),
             "total_portions": row.total_portions, "reserved_portions": reserved.get(row.menu_item_id, 0),
             "remaining_portions": max(0, row.total_portions - reserved.get(row.menu_item_id, 0))}
            for row in rows]


@app.put("/merchants/me/stock/{item_id}")
async def set_daily_stock(item_id: UUID, payload: DailyStockInput,
                          db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    from customer_analytics import MYT
    await expire_stale_drafts(db)
    today = datetime.now(MYT).date()
    if not today <= payload.service_date <= today + timedelta(days=30):
        raise HTTPException(422, "Choose today or a date within the next 30 days.")
    merchant = await require_own_merchant(db, current_user)
    # Checkout takes the same merchant lock before reading stock. This also
    # serializes first-time cap creation with a concurrent checkout.
    await db.execute(select(Merchant.id).where(Merchant.id == merchant.id).with_for_update())
    item = await db.get(MenuItem, item_id)
    if not item or item.merchant_id != merchant.id:
        raise HTTPException(404, "Menu item not found for your stall.")
    existing = (await db.execute(select(DailyItemStock).where(
        DailyItemStock.merchant_id == merchant.id, DailyItemStock.menu_item_id == item_id,
        DailyItemStock.service_date == payload.service_date).with_for_update())).scalars().first()
    reserved = (await reserved_item_quantities(db, merchant.id, payload.service_date, [item_id])).get(item_id, 0)
    if payload.total_portions is not None and payload.total_portions < reserved:
        raise HTTPException(409, f"{reserved} portions are already reserved or sold for this date. The limit cannot be lower.")
    if payload.total_portions is None:
        if existing:
            await db.delete(existing)
    elif existing:
        existing.total_portions = payload.total_portions
        existing.updated_at = datetime.now(timezone.utc)
    else:
        db.add(DailyItemStock(merchant_id=merchant.id, menu_item_id=item_id,
                              service_date=payload.service_date, total_portions=payload.total_portions))
    await db.commit()
    return {"menu_item_id": str(item_id), "service_date": payload.service_date.isoformat(),
            "total_portions": payload.total_portions, "reserved_portions": reserved,
            "remaining_portions": None if payload.total_portions is None else payload.total_portions - reserved}


async def reserved_offer_quantities(db: AsyncSession, offer_ids: list[UUID]) -> dict[UUID, int]:
    if not offer_ids:
        return {}
    result = await db.execute(
        select(OrderItem.surplus_offer_id, func.sum(OrderItem.quantity))
        .join(Order, Order.id == OrderItem.order_id)
        .where(OrderItem.surplus_offer_id.in_(offer_ids),
               Order.status.in_(STOCK_RESERVATION_STATUSES))
        .group_by(OrderItem.surplus_offer_id)
    )
    return {row[0]: int(row[1]) for row in result}


async def reserved_offer_orders(db: AsyncSession, offer_ids: list[UUID]) -> dict[UUID, int]:
    if not offer_ids:
        return {}
    result = await db.execute(
        select(OrderItem.surplus_offer_id, func.count(func.distinct(Order.id)))
        .join(Order, Order.id == OrderItem.order_id)
        .where(OrderItem.surplus_offer_id.in_(offer_ids),
               Order.status.in_(STOCK_RESERVATION_STATUSES))
        .group_by(OrderItem.surplus_offer_id)
    )
    return {row[0]: int(row[1]) for row in result}


async def surplus_offer_payloads(db: AsyncSession, rows: list[tuple], now: datetime) -> list[dict]:
    reserved = await reserved_offer_quantities(db, [offer.id for offer, _, _, _ in rows])
    capped_ids = [offer.id for offer, _, _, _ in rows if getattr(offer, "max_orders", None) is not None]
    order_counts = await reserved_offer_orders(db, capped_ids)
    result = []
    for offer, item, slot, merchant in rows:
        remaining = max(0, offer.total_portions - reserved.get(offer.id, 0))
        max_orders = getattr(offer, "max_orders", None)
        remaining_orders = None if max_orders is None else max(0, max_orders - order_counts.get(offer.id, 0))
        stock = (await db.execute(select(DailyItemStock).where(
            DailyItemStock.merchant_id == offer.merchant_id,
            DailyItemStock.menu_item_id == offer.menu_item_id,
            DailyItemStock.service_date == offer.service_date))).scalars().first()
        if stock:
            by_item = await reserved_item_quantities(db, offer.merchant_id, offer.service_date, [offer.menu_item_id])
            remaining = min(remaining, max(0, stock.total_portions - by_item.get(offer.menu_item_id, 0)))
        schedule = PickupSchedule.model_validate(merchant.pickup_schedule) if getattr(merchant, "pickup_schedule", None) else None
        slot_open = bool(slot and getattr(slot, "is_bookable", True)
                         and slot.current_bookings < slot.max_capacity
                         and not (schedule and is_closed(schedule, slot.time_slot))
                         and (not getattr(slot, "is_automatic", False) or
                              (schedule and slot.time_slot.astimezone(timezone.utc) in candidate_times(schedule, now))))
        live = bool(offer.is_active and offer.expires_at > now and slot_open and slot.time_slot > now
                    and shop_is_public(merchant) and item.is_available and item.approval_status == "approved")
        result.append({"id": str(offer.id), "merchant_id": str(offer.merchant_id),
                       "merchant_name": merchant.name, "merchant_location": merchant.location,
                       "menu_item_id": str(item.id), "menu_item_name": item.name,
                       "description": item.description, "image_url": public_menu_item(item)["image_url"],
                       "regular_price": float(item.price), "sale_price": float(offer.sale_price),
                       "total_portions": offer.total_portions, "remaining_portions": remaining,
                       "max_orders": max_orders, "remaining_orders": remaining_orders,
                       "pickup_slot_id": str(slot.id) if slot else None,
                       "pickup_time": slot.time_slot.isoformat() if slot else None,
                       "expires_at": offer.expires_at.isoformat(), "service_date": offer.service_date.isoformat(),
                       "is_active": offer.is_active,
                       "available": live and remaining > 0 and (remaining_orders is None or remaining_orders > 0)})
    return result


@app.get("/surplus-offers")
async def list_public_surplus_offers(db: AsyncSession = Depends(get_db)):
    await expire_stale_drafts(db)
    now = datetime.now(timezone.utc)
    rows = (await db.execute(
        select(SurplusOffer, MenuItem, PickupSlot, Merchant)
        .join(MenuItem, MenuItem.id == SurplusOffer.menu_item_id)
        .join(Merchant, Merchant.id == SurplusOffer.merchant_id)
        .outerjoin(PickupSlot, PickupSlot.id == SurplusOffer.pickup_slot_id)
        .where(SurplusOffer.is_active.is_(True), SurplusOffer.expires_at > now,
               PickupSlot.time_slot > now, Merchant.is_active.is_(True),
               Merchant.is_preview.is_(False), Merchant.is_deleted.is_(False),
               MenuItem.is_available.is_(True), MenuItem.approval_status == "approved")
        .order_by(SurplusOffer.expires_at).limit(100)
    )).all()
    return [offer for offer in await surplus_offer_payloads(db, rows, now) if offer["available"]]


@app.get("/merchants/me/surplus-offers")
async def list_my_surplus_offers(db: AsyncSession = Depends(get_db),
                                 current_user: User = Depends(get_current_user)):
    merchant = await require_own_merchant(db, current_user)
    now = datetime.now(timezone.utc)
    rows = (await db.execute(
        select(SurplusOffer, MenuItem, PickupSlot, Merchant)
        .join(MenuItem, MenuItem.id == SurplusOffer.menu_item_id)
        .join(Merchant, Merchant.id == SurplusOffer.merchant_id)
        .outerjoin(PickupSlot, PickupSlot.id == SurplusOffer.pickup_slot_id)
        .where(SurplusOffer.merchant_id == merchant.id,
               SurplusOffer.created_at >= now - timedelta(days=30))
        .order_by(SurplusOffer.created_at.desc()).limit(100)
    )).all()
    return await surplus_offer_payloads(db, rows, now)


@app.get("/merchants/me/surplus-impact")
async def get_my_surplus_impact(days: int = Query(default=30, ge=7, le=90),
                                db: AsyncSession = Depends(get_db),
                                current_user: User = Depends(get_current_user)):
    """Report listing and order outcomes; no sale is counted as prevented waste."""
    from customer_analytics import MYT
    from surplus_analytics import summarize_surplus

    merchant = await require_own_merchant(db, current_user)
    now = datetime.now(MYT)
    first = now.date() - timedelta(days=days - 1)
    offers = (await db.execute(select(SurplusOffer).where(
        SurplusOffer.merchant_id == merchant.id, SurplusOffer.service_date >= first,
        SurplusOffer.service_date <= now.date()))).scalars().all()
    offer_ids = [offer.id for offer in offers]
    order_rows = []
    if offer_ids:
        order_rows = (await db.execute(
            select(OrderItem.surplus_offer_id, Order.status, func.sum(OrderItem.quantity),
                   func.sum(OrderItem.quantity * OrderItem.price_at_order))
            .join(Order, Order.id == OrderItem.order_id)
            .where(OrderItem.surplus_offer_id.in_(offer_ids), Order.merchant_id == merchant.id)
            .group_by(OrderItem.surplus_offer_id, Order.status))).all()
    log_keys = {(offer.menu_item_id, offer.service_date) for offer in offers if offer.service_date < now.date()}
    logs = []
    if log_keys:
        logs = (await db.execute(select(DailyFoodLog).where(
            DailyFoodLog.merchant_id == merchant.id, DailyFoodLog.service_date >= first,
            DailyFoodLog.service_date < now.date(),
            DailyFoodLog.menu_item_id.in_({item_id for item_id, _ in log_keys})))).scalars().all()
    return {"period_days": days, "updated_at": now.isoformat(),
            **summarize_surplus(offers, order_rows, logs, now)}


@app.post("/merchants/me/surplus-offers", status_code=201)
async def create_surplus_offer(payload: SurplusOfferCreate, db: AsyncSession = Depends(get_db),
                               current_user: User = Depends(get_current_user)):
    await expire_stale_drafts(db)
    merchant = await require_own_merchant(db, current_user)
    if not payload.confirm_safe_to_sell:
        raise HTTPException(422, "Confirm that these portions are suitable to offer and collect safely.")
    now = datetime.now(timezone.utc)
    expiry = as_malaysia_time(payload.expires_at)
    if expiry <= now:
        raise HTTPException(422, "The offer deadline must be in the future.")
    # Same lock as checkout and stock updates: an offer cannot be created while
    # another checkout is committing its last portion.
    await db.execute(select(Merchant.id).where(Merchant.id == merchant.id).with_for_update())
    now = datetime.now(timezone.utc)
    if expiry <= now:
        raise HTTPException(422, "The offer deadline has passed. Choose a later pickup slot.")
    item = await db.get(MenuItem, payload.menu_item_id)
    slot = await db.get(PickupSlot, payload.pickup_slot_id)
    if not item or item.merchant_id != merchant.id or not item.is_available or item.approval_status != "approved":
        raise HTTPException(404, "Available menu item not found for your stall.")
    if not slot or slot.merchant_id != merchant.id or slot.time_slot <= now:
        raise HTTPException(422, "Choose a future pickup slot for your stall.")
    schedule = PickupSchedule.model_validate(merchant.pickup_schedule) if merchant.pickup_schedule else None
    if (not slot.is_bookable or (schedule and is_closed(schedule, slot.time_slot)) or
            (slot.is_automatic and (not schedule or slot.time_slot.astimezone(timezone.utc) not in candidate_times(schedule, now)))):
        raise HTTPException(422, "This pickup time is closed. Choose an open time for the deal.")
    if slot.current_bookings >= slot.max_capacity:
        raise HTTPException(422, "This pickup time is full. Choose another time for the deal.")
    service_date = slot.time_slot.astimezone(MALAYSIA_TZ).date()
    if service_date != now.astimezone(MALAYSIA_TZ).date():
        raise HTTPException(422, "Surplus meals can only be offered for pickup today.")
    if expiry > slot.time_slot:
        raise HTTPException(422, "The offer deadline must be no later than its pickup time.")
    if payload.sale_price >= item.price:
        raise HTTPException(422, "Set a price below the regular menu price.")
    existing = (await db.execute(select(SurplusOffer.id).where(
        SurplusOffer.merchant_id == merchant.id, SurplusOffer.menu_item_id == item.id,
        SurplusOffer.service_date == service_date, SurplusOffer.is_active.is_(True)))).first()
    if existing:
        raise HTTPException(409, "This dish already has an active surplus offer today. End it before creating another.")
    stock = (await db.execute(select(DailyItemStock).where(
        DailyItemStock.merchant_id == merchant.id, DailyItemStock.menu_item_id == item.id,
        DailyItemStock.service_date == service_date))).scalars().first()
    if stock:
        reserved = (await reserved_item_quantities(db, merchant.id, service_date, [item.id])).get(item.id, 0)
        if payload.total_portions > stock.total_portions - reserved:
            raise HTTPException(409, "The offer exceeds the portions remaining in today's daily limit.")
    offer = SurplusOffer(merchant_id=merchant.id, menu_item_id=item.id, pickup_slot_id=slot.id,
                         service_date=service_date, sale_price=payload.sale_price,
                         total_portions=payload.total_portions, max_orders=payload.max_orders, expires_at=expiry,
                         confirmed_safe_at=now)
    db.add(offer)
    try:
        await db.commit()
        await db.refresh(offer)
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(409, "An active offer for this dish already exists today.") from exc
    return {"id": str(offer.id), "message": "Surplus offer is live until its deadline or portions run out."}


@app.patch("/merchants/me/surplus-offers/{offer_id}/end")
async def end_surplus_offer(offer_id: UUID, db: AsyncSession = Depends(get_db),
                            current_user: User = Depends(get_current_user)):
    merchant = await require_own_merchant(db, current_user)
    await db.execute(select(Merchant.id).where(Merchant.id == merchant.id).with_for_update())
    offer = (await db.execute(select(SurplusOffer).where(
        SurplusOffer.id == offer_id, SurplusOffer.merchant_id == merchant.id).with_for_update())).scalars().first()
    if not offer:
        raise HTTPException(404, "Surplus offer not found for your stall.")
    offer.is_active = False
    await db.commit()
    return {"message": "Surplus offer ended. Existing orders keep their agreed price."}


@app.get("/menu-items/{item_id}/image")
async def get_legacy_menu_image(item_id: UUID, db: AsyncSession = Depends(get_db)):
    """Serve old data-URL photos separately so menu JSON remains small and fast."""
    item = await db.get(MenuItem, item_id)
    data_url = item.image_url if item else None
    if not data_url or not data_url.lstrip().lower().startswith("data:image/"):
        raise HTTPException(status_code=404, detail="Menu image not found.")

    try:
        header, encoded = data_url.split(",", 1)
        media_type = header[5:].split(";", 1)[0].lower()
        if media_type not in ALLOWED_IMAGE_CONTENT_TYPES or ";base64" not in header.lower():
            raise ValueError("Unsupported image data URL")
        image_bytes = base64.b64decode(encoded, validate=True)
    except (ValueError, binascii.Error):
        raise HTTPException(status_code=404, detail="Menu image is invalid.") from None

    if len(image_bytes) > MAX_IMAGE_BYTES:
        raise HTTPException(status_code=413, detail="Legacy menu image is too large.")

    return Response(
        content=image_bytes,
        media_type=media_type,
        headers={"Cache-Control": "public, max-age=86400"},
    )


@app.post("/orders")
@limiter.limit("30/minute")
async def create_order(
    request: Request,
    order_data: OrderCreate, 
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    await expire_stale_drafts(db)
    checkout_key = f"{current_user.id}:{order_data.checkout_key}" if order_data.checkout_key else None
    fingerprint = hashlib.sha256(json.dumps(order_data.model_dump(mode="json", exclude={"checkout_key"}), sort_keys=True).encode()).hexdigest()
    if checkout_key:
        await db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": checkout_key})
        previous = (await db.execute(select(Order).where(Order.checkout_key == checkout_key))).scalars().first()
        if previous:
            if previous.checkout_fingerprint != fingerprint:
                raise HTTPException(409, "This checkout request was already used for another cart.")
            return previous
    # Serialize checkout with changes to daily stock, including the creation
    # of a first cap when there is no stock row to lock yet.
    merchant = (await db.execute(select(Merchant).where(
        Merchant.id == order_data.merchant_id).with_for_update())).scalars().first()
    if not shop_is_public(merchant):
        raise HTTPException(status_code=400, detail="This stall is not taking orders right now.")
    # Lock the slot row so two customers can't both take the last place.
    slot = (await db.execute(
        select(PickupSlot).where(PickupSlot.id == order_data.pickup_slot_id).with_for_update()
    )).scalars().first()
    if not slot:
        raise HTTPException(status_code=404, detail="Pickup slot not found.")
    if slot.merchant_id != order_data.merchant_id:
        raise HTTPException(status_code=400, detail="Pickup slot does not belong to this merchant.")
    if slot.time_slot < datetime.now(timezone.utc):
        raise HTTPException(status_code=400, detail="This pickup time has already passed.")
    schedule = PickupSchedule.model_validate(merchant.pickup_schedule) if getattr(merchant, "pickup_schedule", None) else None
    if not getattr(slot, "is_bookable", True) or (schedule and is_closed(schedule, slot.time_slot)):
        raise HTTPException(status_code=400, detail="This pickup time is no longer available.")
    if getattr(slot, "is_automatic", False) and (not schedule or slot.time_slot.astimezone(timezone.utc) not in candidate_times(schedule, datetime.now(timezone.utc))):
        raise HTTPException(status_code=400, detail="This pickup time is no longer in the merchant's schedule.")
    if slot.current_bookings >= slot.max_capacity:
        raise HTTPException(status_code=400, detail="This pickup slot is fully booked.")

    offer_ids = sorted({line.surplus_offer_id for line in order_data.items if line.surplus_offer_id})
    offers = {}
    if offer_ids:
        offer_rows = (await db.execute(select(SurplusOffer).where(SurplusOffer.id.in_(offer_ids))
                                       .order_by(SurplusOffer.id).with_for_update())).scalars().all()
        offers = {offer.id: offer for offer in offer_rows}
    total_price = Decimal("0.00")
    line_items = []
    requested_by_item: dict[UUID, int] = {}
    requested_by_offer: dict[UUID, int] = {}
    promotions_by_item = await active_promotions(db, order_data.merchant_id)
    for line in order_data.items:
        item = await db.get(MenuItem, line.menu_item_id)
        if not item:
            raise HTTPException(status_code=404, detail=f"Menu item {line.menu_item_id} not found.")
        if item.merchant_id != order_data.merchant_id:
            raise HTTPException(status_code=400, detail="Menu item does not belong to this merchant.")
        if not item.is_available or item.approval_status == "rejected" or float(item.price) <= 0:
            raise HTTPException(status_code=400, detail=f"'{item.name}' is currently unavailable.")
        offer = offers.get(line.surplus_offer_id) if line.surplus_offer_id else None
        if line.surplus_offer_id:
            if (not offer or offer.menu_item_id != item.id or offer.merchant_id != merchant.id
                    or offer.pickup_slot_id != slot.id or not offer.is_active
                    or offer.expires_at <= datetime.now(timezone.utc)
                    or item.approval_status != "approved"
                    or offer.confirmed_safe_at is None):
                raise HTTPException(409, f"The surplus offer for '{item.name}' is no longer available for this pickup slot.")
            requested_by_offer[offer.id] = requested_by_offer.get(offer.id, 0) + line.quantity
        # An explicit surplus offer owns its price; scheduled discounts never stack.
        promotion = promotions_by_item.get(item.id) if not offer else None
        line_price = (money(offer.sale_price) if offer else
                      discounted_price(item.price, promotion) if promotion else money(item.price))
        if line.expected_price is not None and money(line.expected_price) != line_price:
            raise HTTPException(409, f"The price of '{item.name}' changed. Refresh the menu and review your cart before paying.")
        line_total = line_price * line.quantity
        total_price += line_total
        requested_by_item[item.id] = requested_by_item.get(item.id, 0) + line.quantity
        instructions = line.special_instructions.strip() if line.special_instructions else None
        line_items.append((item, line.quantity, instructions or None, line_price, offer.id if offer else None, promotion))

    if requested_by_offer:
        reserved_offers = await reserved_offer_quantities(db, list(requested_by_offer))
        capped_offer_ids = [offer_id for offer_id in requested_by_offer
                            if getattr(offers[offer_id], "max_orders", None) is not None]
        offer_orders = await reserved_offer_orders(db, capped_offer_ids)
        for offer_id, requested in requested_by_offer.items():
            max_orders = getattr(offers[offer_id], "max_orders", None)
            if max_orders is not None and offer_orders.get(offer_id, 0) >= max_orders:
                raise HTTPException(409, "This deal has reached its order limit. Choose the regular menu item or another deal.")
            remaining = offers[offer_id].total_portions - reserved_offers.get(offer_id, 0)
            if requested > remaining:
                raise HTTPException(409, f"Only {max(0, remaining)} surplus portions remain for this offer. Reduce the quantity and try again.")

    stock_rows = (await db.execute(select(DailyItemStock).where(
        DailyItemStock.merchant_id == order_data.merchant_id,
        DailyItemStock.service_date == slot.time_slot.astimezone(MALAYSIA_TZ).date(),
        DailyItemStock.menu_item_id.in_(list(requested_by_item)))
        .order_by(DailyItemStock.menu_item_id).with_for_update())).scalars().all()
    if stock_rows:
        service_date = slot.time_slot.astimezone(MALAYSIA_TZ).date()
        reserved = await reserved_item_quantities(db, order_data.merchant_id, service_date,
                                                   [row.menu_item_id for row in stock_rows])
        item_names = {item.id: item.name for item, *_ in line_items}
        for row in stock_rows:
            remaining = row.total_portions - reserved.get(row.menu_item_id, 0)
            if requested_by_item[row.menu_item_id] > remaining:
                remaining = max(0, remaining)
                noun = "portion" if remaining == 1 else "portions"
                raise HTTPException(409, f"Only {remaining} {noun} of '{item_names[row.menu_item_id]}' remain for {service_date}. Reduce the quantity or choose another pickup day.")

    order_number = new_order_number()
    while (await db.execute(select(Order.id).where(Order.order_number == order_number))).first():
        order_number = new_order_number()

    new_order = Order(
        checkout_key=checkout_key,
        checkout_fingerprint=fingerprint,
        customer_id=current_user.id,
        merchant_id=order_data.merchant_id,
        pickup_slot_id=order_data.pickup_slot_id,
        pickup_service_date=slot.time_slot.astimezone(MALAYSIA_TZ).date(),
        order_number=order_number,
        status="draft",
        total_price=round(total_price, 2),
        transaction_ref=None
    )
    db.add(new_order)

    try:
        await db.flush()
        for item, quantity, instructions, line_price, offer_id, promotion in line_items:
            db.add(OrderItem(
                order_id=new_order.id,
                menu_item_id=item.id,
                quantity=quantity,
                price_at_order=line_price,
                surplus_offer_id=offer_id,
                original_price_at_order=money(item.price),
                discount_at_order=max(Decimal("0.00"), money(item.price) - line_price),
                promotion_id=promotion.id if promotion else None,
                special_instructions=instructions,
            ))
        slot.current_bookings += 1
        await db.commit()
        await db.refresh(new_order)
        return new_order
    except Exception as e:
        await db.rollback()
        logger.exception("Database error creating order")
        raise HTTPException(status_code=400, detail="Something went wrong. Please try again.")


@app.patch("/orders/{order_id}/submit-receipt")
async def submit_order_receipt(
    order_id: UUID,
    receipt_file: UploadFile = File(...),
    payment_reference: Optional[str] = Form(None, max_length=80),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    order = (await db.execute(select(Order).where(Order.id == order_id).with_for_update())).scalars().first()
    if not order:
        raise HTTPException(status_code=404, detail="Order not found.")
    if order.customer_id != current_user.id:
        raise HTTPException(status_code=403, detail="Access denied. You do not own this order.")
    if order.status not in ("draft", "pending_verification", "pending"):
        raise HTTPException(status_code=400, detail="This order has already been checked by the stall, so the receipt can't be changed.")

    # Receipts go to a PRIVATE bucket; the customer, the stall and admins get short-lived links.
    order.transaction_ref = await upload_to_supabase(receipt_file, private=True)
    order.status = "pending_verification"
    order.receipt_submitted_at = datetime.now(timezone.utc)
    await run_receipt_check(db, order, receipt_file, payment_reference)

    try:
        await db.commit()
        await db.refresh(order)
        return {
            "message": "Payment receipt screenshot submitted successfully.",
            "order_number": order.order_number,
            "status": order.status,
            "receipt_url": receipt_link(order.transaction_ref)
        }
    except Exception as e:
        await db.rollback()
        logger.exception("Database error submitting receipt")
        raise HTTPException(status_code=400, detail="Something went wrong. Please try again.")


async def run_receipt_check(db: AsyncSession, order: Order, receipt_file: UploadFile, payment_reference: Optional[str]) -> None:
    """Score the uploaded receipt for re-use / editing (receipt_check.py).
    Best-effort: a failure here must never stop the customer's upload, the
    stall simply sees no check on that order."""
    try:
        await receipt_file.seek(0)
        image = receipt_check.fingerprint(await receipt_file.read(MAX_IMAGE_BYTES + 1))
        reference = receipt_check.normalize_reference(payment_reference)
        matches = [Order.receipt_sha256 == image["sha256"]]
        if reference:
            matches.append(Order.receipt_reference == reference)
        earlier_rows = (await db.execute(
            select(Order.id, Order.order_number, Order.merchant_id, Order.customer_id,
                   Order.receipt_sha256, Order.receipt_reference)
            .where(Order.id != order.id, or_(*matches))
            .limit(20)
        )).all()
        earlier = [{
            "order_label": (f"order {row.order_number or str(row.id)[:8].upper()}"
                            if row.merchant_id == order.merchant_id else "an order at another stall"),
            "sha256": row.receipt_sha256,
            "reference": row.receipt_reference,
            "same_customer": row.customer_id == order.customer_id,
        } for row in earlier_rows]
        rejections = (await db.execute(
            select(func.count(Order.id)).where(
                Order.customer_id == order.customer_id, Order.id != order.id,
                Order.rejection_reason == "invalid_payment")
        )).scalar() or 0
        created_local = order.created_at.astimezone(MALAYSIA_TZ).replace(tzinfo=None) if order.created_at else None
        result = receipt_check.assess(image, reference, earlier, rejections, created_local)
        result["checked_at"] = datetime.now(timezone.utc).isoformat()
        order.receipt_sha256 = image["sha256"]
        order.receipt_reference = reference
        order.receipt_check = result
    except Exception:
        logger.exception("Receipt check failed for order %s; continuing without it", order.id)


# --- PICKUP WAIT-TIME PREDICTION (wait_time.py) ---

WAIT_MODEL_TTL = timedelta(minutes=10)
WAIT_MODEL_HISTORY_DAYS = 120
_wait_models: dict[UUID, tuple[datetime, dict]] = {}


async def stall_wait_model(db: AsyncSession, merchant_id: UUID) -> dict:
    """Fit (or reuse a recent fit of) one stall's ready-vs-slot model.
    Refitting is cheap but the customer order page polls every 15 seconds,
    so the fit is kept for 10 minutes per stall."""
    now = datetime.now(timezone.utc)
    cached = _wait_models.get(merchant_id)
    if cached and now - cached[0] < WAIT_MODEL_TTL:
        return cached[1]
    cutoff = now - timedelta(days=WAIT_MODEL_HISTORY_DAYS)
    rows = (await db.execute(
        select(Order.id, Order.status, Order.created_at, Order.ready_at, PickupSlot.time_slot,
               func.coalesce(func.sum(OrderItem.quantity), 0).label("portions"))
        .join(PickupSlot, Order.pickup_slot_id == PickupSlot.id)
        .outerjoin(OrderItem, OrderItem.order_id == Order.id)
        .where(Order.merchant_id == merchant_id, Order.created_at >= cutoff)
        .group_by(Order.id, PickupSlot.time_slot)
    )).all()
    orders = [{"id": r.id, "status": r.status, "created_at": r.created_at, "ready_at": r.ready_at,
               "slot_time": r.time_slot, "portions": int(r.portions)} for r in rows]
    model = wait_time.fit(wait_time.training_rows(orders))
    _wait_models[merchant_id] = (now, model)
    return model


async def live_slot_load(db: AsyncSession, merchant_id: UUID, order_id: UUID, slot_time: datetime) -> int:
    """Other live orders at this stall booked within 15 minutes of the slot."""
    return (await db.execute(
        select(func.count(Order.id)).join(PickupSlot, Order.pickup_slot_id == PickupSlot.id).where(
            Order.merchant_id == merchant_id, Order.id != order_id,
            Order.status.in_(wait_time.LIVE_STATUSES),
            PickupSlot.time_slot.between(slot_time - wait_time.LOAD_WINDOW, slot_time + wait_time.LOAD_WINDOW))
    )).scalar() or 0


@app.get("/merchants/me/wait-time-model")
async def get_wait_time_model(db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    """How the stall's pickup-time predictions are made and how accurate they
    were on orders the model had not seen (for the stall and for evaluation)."""
    merchant = await require_own_merchant(db, current_user)
    _wait_models.pop(merchant.id, None)
    return await stall_wait_model(db, merchant.id)


@app.get("/orders/{order_id}")
async def get_order(order_id: UUID, db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    result = await db.execute(
        select(Order)
        .where(Order.id == order_id)
        .options(selectinload(Order.items).selectinload(OrderItem.menu_item))
    )
    order = result.scalars().first()
    if not order:
        raise HTTPException(status_code=404, detail="Order not found.")
    allowed = order.customer_id == current_user.id or current_user.role == "admin"
    if not allowed:
        owner = await db.get(Merchant, order.merchant_id)
        allowed = owner is not None and owner.user_id == current_user.id
    if not allowed:
        # Same answer as "not found" so order IDs can't be probed.
        raise HTTPException(status_code=404, detail="Order not found.")

    items_data = [
        {
            "id": str(item.id),
            "menu_item_id": str(item.menu_item_id) if item.menu_item_id else None,
            "name": item.menu_item.name if item.menu_item else "Unknown Dish",
            "quantity": item.quantity,
            "price_at_order": float(item.price_at_order),
            "surplus_offer_id": str(item.surplus_offer_id) if item.surplus_offer_id else None,
            "special_instructions": item.special_instructions,
        }
        for item in order.items
    ]

    merchant = await db.get(Merchant, order.merchant_id)
    slot = await db.get(PickupSlot, order.pickup_slot_id) if order.pickup_slot_id else None
    refund = (await db.execute(select(RefundRequest).where(RefundRequest.order_id == order.id))).scalars().first()
    viewer_role = "admin" if current_user.role == "admin" else ("customer" if order.customer_id == current_user.id else "merchant")
    if viewer_role == "merchant" and refund and refund.admin_approved_at is None:
        refund = None

    pickup_estimate = None
    if slot and order.status in ("pending_verification", "pending", "preparing"):
        try:
            pickup_estimate = wait_time.estimate(
                await stall_wait_model(db, order.merchant_id),
                status=order.status, slot_time=slot.time_slot, created_at=order.created_at,
                portions=sum(item.quantity for item in order.items),
                load=await live_slot_load(db, order.merchant_id, order.id, slot.time_slot),
                now=datetime.now(timezone.utc))
        except Exception:
            logger.exception("Pickup estimate failed for order %s", order.id)

    return {
        "id": str(order.id),
        "merchant_id": str(order.merchant_id),
        "merchant_name": merchant.name if merchant else None,
        "merchant_location": merchant.location if merchant else None,
        "status": order.status,
        "total_price": float(order.total_price),
        "created_at": order.created_at.isoformat() if order.created_at else None,
        "order_number": order.order_number,
        "pickup_time": slot.time_slot.isoformat() if slot else None,
        "transaction_ref": receipt_link(order.transaction_ref),
        "rejection_reason": order.rejection_reason,
        "rejection_note": order.rejection_note,
        "refund": serialize_refund(refund, viewer_role) if refund else None,
        "payment_reference": order.receipt_reference,
        # Risk flags are for the people verifying payment, never the customer.
        "receipt_check": order.receipt_check if viewer_role != "customer" else None,
        "pickup_estimate": pickup_estimate,
        "items": items_data
    }


class RatingInput(BaseModel):
    stars: int = Field(ge=1, le=5)
    note: Optional[str] = Field(default=None, max_length=1000)


@app.post("/orders/{order_id}/rating", status_code=201)
async def submit_order_rating(
    order_id: UUID,
    payload: RatingInput,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Submit or update a 1-5 star rating for a completed order. Customer only."""
    if current_user.role != "customer":
        raise HTTPException(status_code=403, detail="Only customers can rate orders.")

    order = await db.get(Order, order_id)
    if not order or order.customer_id != current_user.id:
        raise HTTPException(status_code=404, detail="Order not found.")
    if order.status != "completed":
        raise HTTPException(status_code=400, detail="Only completed orders can be rated.")

    existing = (await db.execute(
        select(OrderRating).where(OrderRating.order_id == order_id)
    )).scalars().first()

    if existing:
        # Update in place — customer can revise their rating.
        existing.stars = payload.stars
        existing.note = (payload.note or "").strip() or None
        await db.commit()
        return {
            "id": str(existing.id),
            "stars": existing.stars,
            "note": existing.note,
            "created_at": existing.created_at.isoformat() if existing.created_at else None,
        }

    rating = OrderRating(
        order_id=order_id,
        customer_id=current_user.id,
        merchant_id=order.merchant_id,
        stars=payload.stars,
        note=(payload.note or "").strip() or None,
    )
    db.add(rating)
    await db.commit()
    await db.refresh(rating)
    return {
        "id": str(rating.id),
        "stars": rating.stars,
        "note": rating.note,
        "created_at": rating.created_at.isoformat() if rating.created_at else None,
    }


@app.get("/orders/{order_id}/rating")
async def get_order_rating(
    order_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Return the existing rating for this order, or null if none."""
    order = await db.get(Order, order_id)
    if not order:
        raise HTTPException(status_code=404, detail="Order not found.")
    # Customers see their own; merchants see ratings for their stall; admins see all.
    is_owner = order.customer_id == current_user.id
    is_merchant = current_user.role == "merchant"
    is_admin = current_user.role == "admin"
    if not (is_owner or is_admin or is_merchant):
        raise HTTPException(status_code=403, detail="Access denied.")
    if is_merchant and not is_admin:
        merchant = (await db.execute(
            select(Merchant).where(Merchant.user_id == current_user.id, Merchant.id == order.merchant_id)
        )).scalars().first()
        if not merchant:
            raise HTTPException(status_code=404, detail="Order not found.")

    rating = (await db.execute(
        select(OrderRating).where(OrderRating.order_id == order_id)
    )).scalars().first()

    if not rating:
        return {"rating": None}
    return {
        "rating": {
            "id": str(rating.id),
            "stars": rating.stars,
            "note": rating.note,
            "created_at": rating.created_at.isoformat() if rating.created_at else None,
        }
    }


@app.get("/users/me/orders")
async def list_customer_orders(db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    result = await db.execute(
        select(Order)
        .where(Order.customer_id == current_user.id)
        .options(selectinload(Order.items).selectinload(OrderItem.menu_item))
        .order_by(Order.created_at.desc())
    )
    orders = result.scalars().all()

    # Customers need the pickup date front and center -- a slot days away must
    # never look like "today" on this list. Batch-fetch slot times and merchant
    # names in two queries instead of one lookup per order.
    slot_ids = {order.pickup_slot_id for order in orders if order.pickup_slot_id}
    pickup_times: dict[str, Optional[str]] = {}
    if slot_ids:
        slot_rows = (await db.execute(select(PickupSlot.id, PickupSlot.time_slot).where(PickupSlot.id.in_(slot_ids)))).all()
        pickup_times = {str(slot_id): (time_slot.isoformat() if time_slot else None) for slot_id, time_slot in slot_rows}

    merchant_ids = {order.merchant_id for order in orders if order.merchant_id}
    merchant_names: dict[str, str] = {}
    if merchant_ids:
        merchant_rows = (await db.execute(select(Merchant.id, Merchant.name).where(Merchant.id.in_(merchant_ids)))).all()
        merchant_names = {str(merchant_id): name for merchant_id, name in merchant_rows}

    response = []
    for order in orders:
        items_data = [
            {
                "id": str(item.id),
                "name": item.menu_item.name if item.menu_item else "Dish",
                "quantity": item.quantity,
                "price_at_order": float(item.price_at_order),
                "surplus_offer_id": str(item.surplus_offer_id) if item.surplus_offer_id else None,
                "special_instructions": item.special_instructions,
            }
            for item in order.items
        ]
        response.append({
            "id": str(order.id),
            "merchant_id": str(order.merchant_id),
            "merchant_name": merchant_names.get(str(order.merchant_id), "Merchant"),
            "status": order.status,
            "total_price": float(order.total_price),
            "created_at": order.created_at.isoformat() if order.created_at else None,
            "pickup_time": pickup_times.get(str(order.pickup_slot_id)) if order.pickup_slot_id else None,
            # Kept even if the slot is later deleted -- this is the reliable field
            # for "is this order for today", set once at checkout and never moved.
            "pickup_service_date": order.pickup_service_date.isoformat() if order.pickup_service_date else None,
            "items": items_data
        })
    return response


@app.post("/orders/{order_id}/refund/request")
async def request_refund(
    order_id: UUID,
    method: str = Form(...),
    legal_name: Optional[str] = Form(default=None),
    bank_name: Optional[str] = Form(default=None),
    account_number: Optional[str] = Form(default=None),
    duitnow_qr: Optional[UploadFile] = File(default=None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Customer chooses a refund route. Bank/QR details are never returned to the customer API."""
    if method not in {"online_bank", "online_qr", "walk_in"}:
        raise HTTPException(status_code=422, detail="Choose bank transfer, DuitNow QR, or walk-in refund.")

    order = (await db.execute(select(Order).where(Order.id == order_id).with_for_update())).scalars().first()
    if not order or order.customer_id != current_user.id:
        raise HTTPException(status_code=404, detail="Order not found.")
    refund = (await db.execute(
        select(RefundRequest).where(RefundRequest.order_id == order.id).with_for_update()
    )).scalars().first()
    if not refund:
        raise HTTPException(status_code=400, detail="This order is not eligible for a refund request.")
    if refund.status != "awaiting_customer":
        raise HTTPException(status_code=409, detail="A refund method has already been submitted for this order.")

    clean_name = (legal_name or "").strip()
    clean_bank = (bank_name or "").strip()
    clean_account = "".join(ch for ch in (account_number or "") if ch.isalnum())
    if method in {"online_bank", "online_qr"} and not (2 <= len(clean_name) <= 150):
        raise HTTPException(status_code=422, detail="Enter the account holder's legal full name.")
    if method == "online_bank":
        if not (2 <= len(clean_bank) <= 100):
            raise HTTPException(status_code=422, detail="Enter the bank name.")
        if not (6 <= len(clean_account) <= 34):
            raise HTTPException(status_code=422, detail="Enter a valid bank account number.")
    if method == "online_qr" and not duitnow_qr:
        raise HTTPException(status_code=422, detail="Upload the DuitNow QR image for this refund.")

    previous_status = refund.status
    refund.method = method
    if method == "online_bank":
        refund.legal_name_encrypted = encrypt_refund_value(clean_name)
        refund.bank_name_encrypted = encrypt_refund_value(clean_bank)
        refund.account_number_encrypted = encrypt_refund_value(clean_account)
        refund.account_last4 = clean_account[-4:]
    elif method == "online_qr":
        refund.legal_name_encrypted = encrypt_refund_value(clean_name)
        refund.duitnow_qr_path = await upload_to_supabase(
            duitnow_qr, private=True, folder=f"refunds/{refund.id}/customer"
        )
    refund.status = "pending_admin_approval"
    refund.requested_at = datetime.now(timezone.utc)
    refund.updated_at = datetime.now(timezone.utc)
    record_refund_event(db, refund, current_user, "refund_request_submitted_for_admin_review", previous_status, note=method)
    await db.commit()
    await db.refresh(refund)
    return serialize_refund(refund, "customer")


@app.get("/merchants/me/refunds")
async def list_merchant_refunds(
    db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)
):
    if current_user.role != "merchant":
        raise HTTPException(status_code=403, detail="Merchant access required.")
    merchant = (await db.execute(select(Merchant).where(Merchant.user_id == current_user.id))).scalars().first()
    if not merchant:
        raise HTTPException(status_code=404, detail="Merchant profile not found.")
    rows = (await db.execute(
        select(RefundRequest, Order, User)
        .join(Order, Order.id == RefundRequest.order_id)
        .join(User, User.id == RefundRequest.customer_id)
        .where(
            RefundRequest.merchant_id == merchant.id,
            RefundRequest.admin_approved_at.is_not(None),
        )
        .order_by(RefundRequest.created_at.desc())
    )).all()
    refund_ids = [refund.id for refund, _, _ in rows]
    events_by_refund: dict[UUID, list[RefundAuditEvent]] = {refund_id: [] for refund_id in refund_ids}
    if refund_ids:
        events = (await db.execute(
            select(RefundAuditEvent).where(RefundAuditEvent.refund_id.in_(refund_ids)).order_by(RefundAuditEvent.created_at)
        )).scalars().all()
        for event in events:
            events_by_refund.setdefault(event.refund_id, []).append(event)
    response = []
    for refund, order, customer in rows:
        item = serialize_refund(refund, "merchant")
        item.update({
            "order_number": order.order_number,
            "customer_name": customer.name,
            "history": [serialize_refund_event(event, include_evidence=True) for event in events_by_refund.get(refund.id, [])],
        })
        response.append(item)
    return response


@app.post("/refunds/{refund_id}/proof")
async def upload_refund_proof(
    refund_id: UUID,
    proof_file: UploadFile = File(...),
    note: Optional[str] = Form(default=None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    refund = (await db.execute(
        select(RefundRequest).where(RefundRequest.id == refund_id).with_for_update()
    )).scalars().first()
    if not refund:
        raise HTTPException(status_code=404, detail="Refund case not found.")
    role = await require_refund_access(refund, current_user, db)
    if role != "merchant":
        raise HTTPException(status_code=403, detail="Only the order's merchant can upload refund proof.")
    if refund.status not in {"awaiting_refund", "disputed"}:
        raise HTTPException(status_code=409, detail="This refund case is not waiting for merchant evidence.")
    previous_status = refund.status
    refund.proof_path = await upload_to_supabase(
        proof_file, private=True, folder=f"refunds/{refund.id}/merchant"
    )
    refund.merchant_note = (note or "").strip()[:1000] or None
    refund.customer_dispute_note = None
    refund.status = "proof_submitted"
    refund.proof_uploaded_at = datetime.now(timezone.utc)
    refund.updated_at = datetime.now(timezone.utc)
    record_refund_event(
        db, refund, current_user, "refund_proof_uploaded", previous_status,
        note=refund.merchant_note, evidence_path=refund.proof_path,
    )
    await db.commit()
    await db.refresh(refund)
    return serialize_refund(refund, "merchant")


@app.patch("/refunds/{refund_id}/customer-response")
async def customer_refund_response(
    refund_id: UUID,
    response: RefundCustomerResponse,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    refund = (await db.execute(
        select(RefundRequest).where(RefundRequest.id == refund_id).with_for_update()
    )).scalars().first()
    if not refund or refund.customer_id != current_user.id:
        raise HTTPException(status_code=404, detail="Refund case not found.")
    if refund.status != "proof_submitted":
        raise HTTPException(status_code=409, detail="Wait for the merchant to upload refund proof first.")
    note = (response.note or "").strip()
    if response.action == "dispute" and len(note) < 5:
        raise HTTPException(status_code=422, detail="Briefly explain what is wrong with the refund.")
    previous_status = refund.status
    refund.status = "customer_confirmed" if response.action == "confirm" else "disputed"
    refund.customer_dispute_note = note if response.action == "dispute" else None
    refund.customer_responded_at = datetime.now(timezone.utc)
    refund.updated_at = datetime.now(timezone.utc)
    record_refund_event(
        db, refund, current_user,
        "refund_confirmed" if response.action == "confirm" else "refund_disputed",
        previous_status, note=note,
    )
    await db.commit()
    await db.refresh(refund)
    return serialize_refund(refund, "customer")


@app.get("/admin/refunds")
async def list_admin_refunds(
    db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)
):
    if current_user.role != "admin":
        raise HTTPException(status_code=403, detail="Admin access required.")
    rows = (await db.execute(
        select(RefundRequest, Order, User, Merchant)
        .join(Order, Order.id == RefundRequest.order_id)
        .join(User, User.id == RefundRequest.customer_id)
        .join(Merchant, Merchant.id == RefundRequest.merchant_id)
        .order_by(RefundRequest.created_at.desc())
        .limit(500)
    )).all()
    refund_ids = [refund.id for refund, _, _, _ in rows]
    events_by_refund: dict[UUID, list[RefundAuditEvent]] = {refund_id: [] for refund_id in refund_ids}
    if refund_ids:
        events = (await db.execute(
            select(RefundAuditEvent).where(RefundAuditEvent.refund_id.in_(refund_ids)).order_by(RefundAuditEvent.created_at)
        )).scalars().all()
        for event in events:
            events_by_refund.setdefault(event.refund_id, []).append(event)
    response = []
    for refund, order, customer, merchant in rows:
        item = serialize_refund(refund, "admin")
        item.update({
            "order_number": order.order_number,
            "customer_name": customer.name,
            "customer_email": customer.email,
            "merchant_name": merchant.name,
            "history": [serialize_refund_event(event, include_evidence=True) for event in events_by_refund.get(refund.id, [])],
        })
        response.append(item)
    return response


@app.patch("/admin/refunds/{refund_id}/review")
async def review_refund(
    refund_id: UUID,
    review: RefundAdminReview,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if current_user.role != "admin":
        raise HTTPException(status_code=403, detail="Admin access required.")
    refund = (await db.execute(
        select(RefundRequest).where(RefundRequest.id == refund_id).with_for_update()
    )).scalars().first()
    if not refund:
        raise HTTPException(status_code=404, detail="Refund case not found.")
    note = (review.note or "").strip()
    previous_status = refund.status
    if review.action == "approve":
        if refund.admin_approved_at is not None:
            raise HTTPException(status_code=409, detail="This refund request has already been approved for the merchant.")
        if refund.status not in {"pending_admin_approval", "awaiting_refund"}:
            raise HTTPException(status_code=409, detail="The customer must submit a refund method before admin approval.")
        refund.status = "awaiting_refund"
        refund.admin_approved_at = datetime.now(timezone.utc)
        refund.admin_approved_by = current_user.id
    elif review.action == "verify":
        if refund.status not in {"customer_confirmed", "disputed"}:
            raise HTTPException(status_code=409, detail="The customer must confirm the refund, or report a dispute, before the case can be closed.")
        if refund.status == "disputed" and not note:
            raise HTTPException(status_code=422, detail="Record the dispute resolution before closing this case.")
        refund.status = "verified"
        refund.verified_at = datetime.now(timezone.utc)
    else:
        if not note:
            raise HTTPException(status_code=422, detail="Explain what the merchant needs to correct.")
        refund.status = "awaiting_refund"
        refund.verified_at = None
        refund.proof_path = None
        refund.proof_uploaded_at = None
    refund.admin_note = note or None
    refund.updated_at = datetime.now(timezone.utc)
    await log_admin_action(
        db, current_user, "refund.review",
        f"Refund case {str(refund.id)[:8]}: {review.action} ({previous_status} → {refund.status})",
        target_type="refund", target_id=refund.id,
    )
    record_refund_event(
        db, refund, current_user,
        (
            "refund_approved_for_merchant" if review.action == "approve"
            else "refund_verified" if review.action == "verify"
            else "refund_returned_to_merchant"
        ),
        previous_status, note=note,
    )
    await db.commit()
    await db.refresh(refund)
    return serialize_refund(refund, "admin")


@app.get("/merchants/{merchant_id}/orders")
async def list_merchant_orders(merchant_id: UUID, db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    merchant = await db.get(Merchant, merchant_id)
    if not merchant or (current_user.role != "admin" and (current_user.role != "merchant" or merchant.user_id != current_user.id)):
        raise HTTPException(status_code=403, detail="Access denied.")
    
    result = await db.execute(
        select(Order)
        .where(
            Order.merchant_id == merchant_id,
            Order.status != "draft"
        )
        .options(
            selectinload(Order.items).selectinload(OrderItem.menu_item),
            selectinload(Order.customer)
        )
        .order_by(Order.created_at.desc())
    )
    orders = result.scalars().all()

    # Vendors need the pickup time to actually prep in time — batch-fetch every
    # slot referenced by these orders in one query instead of one lookup each.
    slot_ids = {order.pickup_slot_id for order in orders if order.pickup_slot_id}
    pickup_times: dict[str, Optional[str]] = {}
    if slot_ids:
        slot_rows = (await db.execute(select(PickupSlot.id, PickupSlot.time_slot).where(PickupSlot.id.in_(slot_ids)))).all()
        pickup_times = {str(slot_id): (time_slot.isoformat() if time_slot else None) for slot_id, time_slot in slot_rows}

    # Wait-time estimates for orders still being prepared. Slot load is counted
    # from the orders already loaded here rather than one query per order.
    now = datetime.now(timezone.utc)
    active_statuses = ("pending_verification", "pending", "preparing")
    slot_datetimes = {key: datetime.fromisoformat(value) for key, value in pickup_times.items() if value}
    live_slots = [(order.id, slot_datetimes[str(order.pickup_slot_id)]) for order in orders
                  if order.status in wait_time.LIVE_STATUSES and str(order.pickup_slot_id) in slot_datetimes]
    wait_model = None
    if any(order.status in active_statuses for order in orders):
        try:
            wait_model = await stall_wait_model(db, merchant_id)
        except Exception:
            logger.exception("Could not fit wait-time model for merchant %s", merchant_id)

    response = []
    for order in orders:
        pickup_estimate = None
        slot_time = slot_datetimes.get(str(order.pickup_slot_id))
        if wait_model and slot_time and order.status in active_statuses:
            pickup_estimate = wait_time.estimate(
                wait_model, status=order.status, slot_time=slot_time, created_at=order.created_at,
                portions=sum(item.quantity for item in order.items),
                load=wait_time.slot_load(slot_time, [when for oid, when in live_slots if oid != order.id]),
                now=now)
        items_data = [
            {
                "id": str(item.id),
                "name": item.menu_item.name if item.menu_item else "Dish",
                "quantity": item.quantity,
                "price_at_order": float(item.price_at_order),
                "surplus_offer_id": str(item.surplus_offer_id) if item.surplus_offer_id else None,
                "special_instructions": item.special_instructions,
            }
            for item in order.items
        ]
        response.append({
            "id": str(order.id),
            "customer_id": str(order.customer_id),
            "customer_name": order.customer.name if order.customer else "Customer",
            "status": order.status,
            "total_price": float(order.total_price),
            "created_at": order.created_at.isoformat() if order.created_at else None,
            "pickup_time": pickup_times.get(str(order.pickup_slot_id)) if order.pickup_slot_id else None,
            "transaction_ref": receipt_link(order.transaction_ref),
            "order_number": getattr(order, "order_number", None),
            "rejection_reason": order.rejection_reason,
            "rejection_note": order.rejection_note,
            "payment_reference": order.receipt_reference,
            "receipt_check": order.receipt_check,
            "pickup_estimate": pickup_estimate,
            "items": items_data
        })
    return response


@app.patch("/orders/{order_id}/status")
async def update_order_status(
    order_id: UUID,
    status_update: OrderStatusUpdate,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    result = await db.execute(
        select(Order).where(Order.id == order_id).with_for_update().options(
            selectinload(Order.customer),
            selectinload(Order.items).selectinload(OrderItem.menu_item),
        )
    )
    order = result.scalars().first()
    if not order:
        raise HTTPException(status_code=404, detail="Order not found.")

    if current_user.role != "merchant":
        raise HTTPException(status_code=403, detail="Only merchants can update order status.")
    merchant = (await db.execute(
        select(Merchant).where(Merchant.id == order.merchant_id, Merchant.user_id == current_user.id)
    )).scalars().first()
    if not merchant:
        raise HTTPException(status_code=403, detail="You can only update orders for your own merchant account.")

    new_status = status_update.status
    if order.status == "draft":
        raise HTTPException(status_code=400, detail="The customer hasn't uploaded a payment receipt yet.")
    if new_status not in ORDER_TRANSITIONS.get(order.status, set()):
        raise HTTPException(status_code=400, detail=f"An order that is '{order.status}' can't be changed to '{new_status}'.")

    try:
        order.status = new_status
        if new_status == "preparing":
            order.accepted_at = datetime.now(timezone.utc)
        elif new_status == "ready":
            order.ready_at = datetime.now(timezone.utc)
            _wait_models.pop(order.merchant_id, None)  # a new finished order: refit on next request
        if new_status == "rejected":
            if not status_update.rejection_reason:
                raise HTTPException(status_code=422, detail="Select a rejection reason so the customer receives the correct next steps.")
            order.rejection_reason = status_update.rejection_reason
            order.rejection_note = (status_update.rejection_note or "").strip() or None
            if status_update.rejection_reason == "other" and not order.rejection_note:
                raise HTTPException(status_code=422, detail="Explain the other rejection reason to the customer.")
            await release_slot(order, db)
        await db.commit()
    except HTTPException:
        await db.rollback()
        raise
    except IntegrityError as exc:
        await db.rollback()
        reference = secrets.token_hex(4).upper()
        logger.exception(
            "Order status integrity failure reference=%s order_id=%s requested_status=%s",
            reference, order_id, new_status,
        )
        raise HTTPException(
            status_code=409,
            detail=f"The rejection conflicted with an existing order record. Nothing was changed. Support reference: {reference}.",
        ) from exc
    except DBAPIError as exc:
        await db.rollback()
        reference = secrets.token_hex(4).upper()
        logger.exception(
            "Order status database failure reference=%s order_id=%s requested_status=%s",
            reference, order_id, new_status,
        )
        raise HTTPException(
            status_code=503,
            detail=f"The database could not save this rejection. Nothing was changed. Retry once; if it repeats, send support reference {reference} to the admin.",
        ) from exc
    except Exception as exc:
        await db.rollback()
        reference = secrets.token_hex(4).upper()
        logger.exception(
            "Unexpected order status failure reference=%s order_id=%s requested_status=%s",
            reference, order_id, new_status,
        )
        raise HTTPException(
            status_code=500,
            detail=f"The order could not be updated. Nothing was changed. Send support reference {reference} to the admin.",
        ) from exc

    # The rejection itself is now safely committed. Opening a refund case is a
    # separate, best-effort step done afterwards: if it fails for any reason
    # (a stray duplicate row, a lock conflict, anything), that must never roll
    # back or block the rejection the merchant just made. Worst case, an
    # admin opens the refund case by hand from the admin panel.
    refund_case = None
    if (
        new_status == "rejected"
        and status_update.rejection_reason in REFUND_ELIGIBLE_REJECTION_REASONS
        and order.transaction_ref
    ):
        try:
            refund_case = (await db.execute(
                select(RefundRequest).where(RefundRequest.order_id == order.id)
            )).scalars().first()
            if not refund_case:
                refund_case = RefundRequest(
                    order_id=order.id,
                    customer_id=order.customer_id,
                    merchant_id=order.merchant_id,
                    amount=order.total_price,
                    status="awaiting_customer",
                    reason=status_update.rejection_reason,
                    rejection_note=order.rejection_note,
                )
                db.add(refund_case)
                await db.flush()
                record_refund_event(
                    db, refund_case, current_user, "refund_case_opened", None,
                    note=order.rejection_note or status_update.rejection_reason,
                )
            await db.commit()
        except Exception:
            await db.rollback()
            reference = secrets.token_hex(4).upper()
            logger.exception(
                "Refund case could not be auto-opened after rejection reference=%s order_id=%s",
                reference, order_id,
            )
            refund_case = None

    # SDG-11 metrics: record on order completion (best-effort — never blocks the merchant's screen).
    # Three metric rows per completed order:
    #   portions_sold  — total items collected (tracks food access / demand fulfilment)
    #   order_value    — RM total (economic participation proxy)
    #   surplus_uptake — 1 if any item came from a surplus/rescued offer, else 0
    if new_status == "completed":
        try:
            portions = sum(oi.quantity for oi in order.items)
            has_surplus = any(getattr(oi, "surplus_offer_id", None) for oi in order.items)
            for metric_type, value in [
                ("portions_sold", Decimal(str(portions))),
                ("order_value",   Decimal(str(order.total_price))),
                ("surplus_uptake", Decimal("1") if has_surplus else Decimal("0")),
            ]:
                db.add(SDGMetric(
                    order_id=order.id,
                    metric_type=metric_type,
                    value=value,
                ))
            await db.commit()
        except Exception:
            await db.rollback()
            logger.exception("SDGMetric write failed for order %s — continuing", order_id)

    customer = order.customer
    if new_status == "ready" and customer and customer.email and not customer.email.endswith("@" + DELETED_EMAIL_DOMAIN):
        slot = await db.get(PickupSlot, order.pickup_slot_id) if order.pickup_slot_id else None
        pickup_time = slot.time_slot.astimezone(MALAYSIA_TZ).strftime("%I:%M %p") if slot else "your scheduled slot"
        # Runs after the response is sent (in a worker thread), so slow SMTP never holds up the stall's screen.
        background_tasks.add_task(
            send_order_ready_email,
            customer_email=customer.email,
            customer_name=customer.name,
            order_number=order.order_number or str(order.id)[:8].upper(),
            merchant_name=merchant.name,
            merchant_location=merchant.location or "Campus Stall",
            pickup_time=pickup_time,
            items=[
                {
                    "name": oi.menu_item.name if oi.menu_item else "Item",
                    "quantity": oi.quantity,
                    "price": float(oi.price_at_order),
                    "special_instructions": oi.special_instructions,
                }
                for oi in order.items
            ],
            total_price=float(order.total_price),
            order_id=str(order.id),
            receipt_url=receipt_link(order.transaction_ref),
        )

    return {
        "message": "Order status updated successfully",
        "order_id": str(order.id),
        "new_status": order.status,
        "refund_eligible": refund_case is not None,
    }



@app.get("/admin/audit-log/access")
async def admin_audit_log_access(current_user: User = Depends(get_current_user)):
    """Lets the frontend quietly decide whether to show the Activity tab at all.

    Always 200 with a boolean -- never 403/404 here -- so this check itself gives
    nothing away to an admin who isn't on the list.
    """
    return {"allowed": current_user.role == "admin" and is_super_admin(current_user)}


@app.get("/admin/audit-log")
async def admin_audit_log(
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    target_type: Optional[str] = Query(default=None),
    actor_email: Optional[str] = Query(default=None),
    q: Optional[str] = Query(default=None, description="Search within the summary / target label"),
    days: Optional[int] = Query(default=None, ge=1, le=365, description="Only entries from the last N days"),
    since: Optional[datetime] = Query(default=None, description="Only entries at/after this timestamp (overrides `days` if both given)"),
    until: Optional[datetime] = Query(default=None, description="Only entries at/before this timestamp"),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    # Deliberately 404, not 403: an admin who isn't one of the two founders should
    # see this look exactly like a route that doesn't exist.
    if current_user.role != "admin" or not is_super_admin(current_user):
        raise HTTPException(status_code=404, detail="Not found.")

    stmt = select(AdminAuditLog)
    if target_type:
        stmt = stmt.where(AdminAuditLog.target_type == target_type)
    if actor_email:
        stmt = stmt.where(func.lower(AdminAuditLog.actor_email) == actor_email.strip().lower())
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(AdminAuditLog.summary.ilike(like), AdminAuditLog.target_label.ilike(like)))
    effective_since = since or (datetime.now(timezone.utc) - timedelta(days=days) if days else None)
    if effective_since:
        stmt = stmt.where(AdminAuditLog.created_at >= effective_since)
    if until:
        stmt = stmt.where(AdminAuditLog.created_at <= until)
    total = (await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one()
    rows = (await db.execute(
        stmt.order_by(AdminAuditLog.created_at.desc()).offset(offset).limit(limit)
    )).scalars().all()
    return {
        "total": total,
        "limit": limit,
        "offset": offset,
        "entries": [
            {
                "id": str(r.id),
                "created_at": r.created_at.isoformat() if r.created_at else None,
                "actor_name": r.actor_name,
                "actor_email": r.actor_email,
                "action": r.action,
                "target_type": r.target_type,
                "target_id": r.target_id,
                "target_label": r.target_label,
                "summary": r.summary,
                "details": r.details,
            }
            for r in rows
        ],
    }


@app.get("/admin/users")
async def list_all_users(db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    if current_user.role != "admin":
        raise HTTPException(status_code=403, detail="Access denied. Admin privileges required.")
    
    result = await db.execute(select(User).order_by(User.created_at.desc()))
    users = result.scalars().all()
    
    response_data = []
    for u in users:
        response_data.append({
            "id": str(u.id),
            "name": u.name,
            "email": u.email,
            "phone_number": u.phone_number or "N/A",
            "role": u.role,
            "created_at": u.created_at.isoformat() if u.created_at else None,
            "is_deleted": bool(u.is_deleted),
            "deleted_at": u.deleted_at.isoformat() if u.deleted_at else None
        })
    return response_data



@app.get("/admin/orders")
async def admin_list_all_orders(
    status_filter: Optional[str] = Query(default=None, alias="status"),
    merchant_id: Optional[UUID] = Query(default=None),
    limit: int = Query(default=500, ge=1, le=2000),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Site-wide order/transaction ledger for the admin Transactions tab — every stall, newest first."""
    if current_user.role != "admin":
        raise HTTPException(status_code=403, detail="Admin privileges required.")

    query = (
        select(Order)
        .where(Order.status != "draft")
        .options(
            selectinload(Order.items).selectinload(OrderItem.menu_item),
            selectinload(Order.customer),
        )
        .order_by(Order.created_at.desc())
        .limit(limit)
    )
    if status_filter:
        query = query.where(Order.status == status_filter)
    if merchant_id:
        query = query.where(Order.merchant_id == merchant_id)
    orders = (await db.execute(query)).scalars().all()

    # Resolve merchant names in one query rather than one lookup per order.
    merchant_ids = {o.merchant_id for o in orders if o.merchant_id}
    merchant_names: dict[str, str] = {}
    if merchant_ids:
        rows = (await db.execute(select(Merchant.id, Merchant.name).where(Merchant.id.in_(merchant_ids)))).all()
        merchant_names = {str(mid): name for mid, name in rows}

    response = []
    for order in orders:
        items_data = [
            {
                "name": item.menu_item.name if item.menu_item else "Dish",
                "quantity": item.quantity,
                "price_at_order": float(item.price_at_order),
            }
            for item in order.items
        ]
        response.append({
            "id": str(order.id),
            "order_number": getattr(order, "order_number", None),
            "status": order.status,
            "total_price": float(order.total_price),
            "created_at": order.created_at.isoformat() if order.created_at else None,
            "customer_name": order.customer.name if order.customer else "Customer",
            "merchant_id": str(order.merchant_id),
            "merchant_name": merchant_names.get(str(order.merchant_id), "Unknown stall"),
            "transaction_ref": receipt_link(order.transaction_ref),
            "items": items_data,
        })
    return response



@app.post("/events", response_model=dict)
async def create_event(
    event_data: EventCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    if current_user.role != "admin":
        raise HTTPException(status_code=403, detail="Only admins can create events.")
    
    if event_data.start_time.tzinfo is None or event_data.end_time.tzinfo is None or event_data.end_time <= event_data.start_time:
        raise HTTPException(status_code=422, detail="Provide a valid start and end time with timezone.")
    # Event placement is always explicit. Shops remain on the normal campus
    # marketplace until an administrator selects them for this event.
    merchant_ids = set(event_data.merchant_ids)

    for merchant_id in merchant_ids:
        if not await db.get(Merchant, merchant_id):
            raise HTTPException(status_code=404, detail="Merchant not found.")
    new_event = Event(
        name=event_data.name,
        description=event_data.description,
        location=event_data.location,
        event_date=event_data.event_date,
        start_time=event_data.start_time,
        end_time=event_data.end_time,
        banner_image_url=event_data.banner_image_url
    )
    db.add(new_event)
    await db.flush()
    
    for merchant_id in merchant_ids:
        event_merchant = EventMerchant(event_id=new_event.id, merchant_id=merchant_id)
        db.add(event_merchant)
    
    await log_admin_action(
        db, current_user, "event.create",
        f"Created event '{new_event.name}' with {len(merchant_ids)} vendor(s)",
        target_type="event", target_id=new_event.id, target_label=new_event.name,
    )
    await db.commit()
    await db.refresh(new_event)
    return {
        "id": str(new_event.id),
        "name": new_event.name,
        "merchant_count": len(merchant_ids),
        "message": "Event created successfully",
    }


@app.get("/events")
async def list_events(db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    result = await db.execute(
        select(Event).where(Event.is_active.is_(True)).order_by(Event.event_date.desc())
    )
    events = result.scalars().all()
    return [
        {
            "id": str(e.id),
            "name": e.name,
            "description": e.description,
            "location": e.location,
            "event_date": e.event_date,
            "start_time": e.start_time,
            "end_time": e.end_time,
            "banner_image_url": e.banner_image_url,
            "created_at": e.created_at
        }
        for e in events
    ]


@app.get("/events/featured-merchants")
async def featured_event_merchants(db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    # Only vendors deliberately assigned by an administrator belong in the
    # Payvolution widget. Everyone else remains in Browse Campus Stalls.
    now = datetime.now(timezone.utc)
    event = (await db.execute(
        select(Event)
        .where(Event.is_active.is_(True), Event.start_time <= now, Event.end_time >= now)
        .order_by(Event.start_time.asc())
        .limit(1)
    )).scalars().first()
    if not event:
        return []
    result = await db.execute(
        select(Merchant).join(EventMerchant, EventMerchant.merchant_id == Merchant.id)
        .where(EventMerchant.event_id == event.id, EventMerchant.is_active.is_(True),
               Merchant.is_active.is_not(False), Merchant.is_preview.is_not(True), Merchant.is_deleted.is_not(True)).distinct()
    )
    merchants = result.scalars().all()
    return [{"id": str(m.id), "name": m.name, "location": m.location, "description": m.description}
            for m in merchants]


@app.get("/admin/merchants")
async def admin_merchants(db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    if current_user.role != "admin":
        raise HTTPException(status_code=403, detail="Admin privileges required.")
    rows = (await db.execute(select(Merchant, User).join(User, Merchant.user_id == User.id).order_by(Merchant.name))).all()
    return [{"id": str(m.id), "name": m.name, "location": m.location, "description": m.description,
             "duitnow_qr_url": m.duitnow_qr_url, "is_active": m.is_active,
             "owner_name": u.name, "email": u.email, "phone_number": u.phone_number}
            for m, u in rows]


@app.get("/events/{event_id}")
async def get_event(event_id: UUID, db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    event = await db.get(Event, event_id)
    if not event:
        raise HTTPException(status_code=404, detail="Event not found.")
    
    result = await db.execute(
        select(EventMerchant).where(EventMerchant.event_id == event_id, EventMerchant.is_active.is_(True))
    )
    event_merchants = result.scalars().all()
    merchant_ids = [em.merchant_id for em in event_merchants]
    
    merchants = []
    for merchant_id in merchant_ids:
        merchant = await db.get(Merchant, merchant_id)
        if shop_is_public(merchant):
            merchants.append({
                "id": str(merchant.id),
                "name": merchant.name,
                "description": merchant.description,
                "location": merchant.location
            })
    
    return {
        "id": str(event.id),
        "name": event.name,
        "description": event.description,
        "location": event.location,
        "event_date": event.event_date,
        "start_time": event.start_time,
        "end_time": event.end_time,
        "banner_image_url": event.banner_image_url,
        "merchants": merchants,
        "created_at": event.created_at
    }


@app.get("/events/{event_id}/merchants")
async def get_event_merchants(event_id: UUID, db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    event = await db.get(Event, event_id)
    if not event:
        raise HTTPException(status_code=404, detail="Event not found.")
    
    result = await db.execute(
        select(EventMerchant).where(EventMerchant.event_id == event_id, EventMerchant.is_active.is_(True))
    )
    event_merchants = result.scalars().all()
    
    merchants_with_items = []
    
    # An empty event stays empty until an administrator selects vendors.
    merchant_rows = [(await db.get(Merchant, membership.merchant_id), getattr(membership, "stall_number", None))
                     for membership in event_merchants]

    for merchant, stall_number in merchant_rows:
        if not shop_is_public(merchant):
            continue
            
        items_result = await db.execute(select(MenuItem).where(MenuItem.merchant_id == merchant.id))
        items = items_result.scalars().all()
        
        merchants_with_items.append({
            "id": str(merchant.id),
            "name": merchant.name,
            "description": merchant.description,
            "location": merchant.location,
            "stall_number": stall_number,
            "items": [
                {
                    "id": str(item.id),
                    "name": item.name,
                    "description": item.description,
                    "price": float(item.price),
                    "image_url": item.image_url,
                    "is_active": getattr(item, "is_active", True),
                    "is_available": getattr(item, "is_available", True)
                }
                for item in items
            ]
        })
        
    return merchants_with_items


@app.post("/events/{event_id}/merchants")
async def add_merchant_to_event(
    event_id: UUID,
    merchant_data: EventMerchantAdd,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    if current_user.role != "admin":
        raise HTTPException(status_code=403, detail="Only admins can manage event merchants.")
    
    event = await db.get(Event, event_id)
    if not event:
        raise HTTPException(status_code=404, detail="Event not found.")
    
    merchant = await db.get(Merchant, merchant_data.merchant_id)
    if not merchant:
        raise HTTPException(status_code=404, detail="Merchant not found.")
    
    result = await db.execute(
        select(EventMerchant).where(
            (EventMerchant.event_id == event_id) & (EventMerchant.merchant_id == merchant_data.merchant_id)
        )
    )
    if result.scalars().first():
        raise HTTPException(status_code=400, detail="Merchant already added to this event.")
    
    event_merchant = EventMerchant(
        event_id=event_id,
        merchant_id=merchant_data.merchant_id,
        stall_number=merchant_data.stall_number
    )
    db.add(event_merchant)
    await log_admin_action(
        db, current_user, "event.add_merchant",
        f"Added '{merchant.name}' to event '{event.name}'",
        target_type="event", target_id=event.id, target_label=event.name,
    )
    await db.commit()
    
    return {"message": "Merchant added to event successfully"}


@app.get("/admin/events/{event_id}/merchant-ids")
async def admin_event_merchant_ids(
    event_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if current_user.role != "admin":
        raise HTTPException(status_code=403, detail="Admin privileges required.")
    if not await db.get(Event, event_id):
        raise HTTPException(status_code=404, detail="Event not found.")
    result = await db.execute(
        select(EventMerchant.merchant_id).where(
            EventMerchant.event_id == event_id,
            EventMerchant.is_active.is_(True),
        )
    )
    return [str(row[0]) for row in result]


@app.delete("/events/{event_id}")
async def delete_event(
    event_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if current_user.role != "admin":
        raise HTTPException(status_code=403, detail="Only admins can delete events.")
    event = await db.get(Event, event_id)
    if not event:
        raise HTTPException(status_code=404, detail="Event not found.")
    event_name = event.name
    memberships = (await db.execute(select(EventMerchant).where(EventMerchant.event_id == event_id))).scalars().all()
    for membership in memberships:
        await db.delete(membership)
    await db.delete(event)
    await log_admin_action(
        db, current_user, "event.delete",
        f"Deleted event '{event_name}'",
        target_type="event", target_id=event_id, target_label=event_name,
    )
    await db.commit()
    return {"message": "Event deleted. Its vendors are back in Browse Campus Stalls."}


@app.delete("/events/{event_id}/merchants/{merchant_id}")
async def remove_merchant_from_event(
    event_id: UUID,
    merchant_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if current_user.role != "admin":
        raise HTTPException(status_code=403, detail="Only admins can manage event merchants.")
    membership = (await db.execute(select(EventMerchant).where(
        EventMerchant.event_id == event_id,
        EventMerchant.merchant_id == merchant_id,
    ))).scalars().first()
    if not membership:
        raise HTTPException(status_code=404, detail="Merchant is not assigned to this event.")
    removed_merchant = await db.get(Merchant, merchant_id)
    removed_event = await db.get(Event, event_id)
    await db.delete(membership)
    await log_admin_action(
        db, current_user, "event.remove_merchant",
        f"Removed '{removed_merchant.name if removed_merchant else merchant_id}' from event '{removed_event.name if removed_event else event_id}'",
        target_type="event", target_id=event_id, target_label=removed_event.name if removed_event else None,
    )
    await db.commit()
    return {"message": "Merchant removed from event."}



class AdminMerchantProfileUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    location: Optional[str] = None

class MenuItemApproval(BaseModel):
    approval_status: Literal["approved", "rejected"]

class MerchantOrderUpdate(BaseModel):
    ordered_ids: List[UUID]

class EventUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    location: Optional[str] = None
    event_date: Optional[date] = None
    start_time: Optional[datetime] = None
    end_time: Optional[datetime] = None
    event_url: Optional[str] = None


@app.patch("/admin/merchants/{merchant_id}")
async def admin_update_merchant(
    merchant_id: UUID,
    payload: AdminMerchantProfileUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if current_user.role != "admin":
        raise HTTPException(status_code=403, detail="Admin privileges required.")
    merchant = await db.get(Merchant, merchant_id)
    if not merchant:
        raise HTTPException(status_code=404, detail="Merchant not found.")
    before = {"name": merchant.name, "description": merchant.description, "location": merchant.location}
    changed_fields = []
    if payload.name is not None and payload.name.strip() != merchant.name:
        merchant.name = payload.name.strip()
        changed_fields.append("name")
    if payload.description is not None and payload.description != merchant.description:
        merchant.description = payload.description
        changed_fields.append("description")
    if payload.location is not None and payload.location != merchant.location:
        merchant.location = payload.location
        changed_fields.append("location")
    try:
        if changed_fields:
            await log_admin_action(
                db, current_user, "merchant.edit",
                f"Edited {', '.join(changed_fields)} for stall '{before['name']}'",
                target_type="merchant", target_id=merchant.id, target_label=merchant.name,
                details={"before": before, "after": {"name": merchant.name, "description": merchant.description, "location": merchant.location}},
            )
        await db.commit()
        await db.refresh(merchant)
        return {"message": "Merchant profile updated.", "id": str(merchant.id), "name": merchant.name, "location": merchant.location, "description": merchant.description}
    except Exception as e:
        await db.rollback()
        logger.exception("Database error in admin merchant update")
        raise HTTPException(status_code=400, detail="Something went wrong. Please try again.")


@app.patch("/admin/merchants/{merchant_id}/toggle-active")
async def admin_toggle_merchant_active(
    merchant_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if current_user.role != "admin":
        raise HTTPException(status_code=403, detail="Admin privileges required.")
    merchant = await db.get(Merchant, merchant_id)
    if not merchant:
        raise HTTPException(status_code=404, detail="Merchant not found.")
    merchant.is_active = not merchant.is_active
    await log_admin_action(
        db, current_user, "merchant.activate" if merchant.is_active else "merchant.deactivate",
        f"{'Activated' if merchant.is_active else 'Deactivated'} stall '{merchant.name}'",
        target_type="merchant", target_id=merchant.id, target_label=merchant.name,
    )
    await db.commit()
    await db.refresh(merchant)
    return {"message": f"Merchant {'activated' if merchant.is_active else 'deactivated'}.", "is_active": merchant.is_active}


@app.patch("/merchants/me/toggle-active")
async def toggle_my_merchant_active(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Lets a vendor pause/resume their own stall — same effect as the admin toggle, scoped to their own merchant."""
    if current_user.role != "merchant":
        raise HTTPException(status_code=403, detail="Merchant privileges required.")
    result = await db.execute(select(Merchant).where(Merchant.user_id == current_user.id))
    merchant = result.scalars().first()
    if not merchant:
        raise HTTPException(status_code=404, detail="No merchant profile found for this user.")
    if merchant.is_deleted:
        raise HTTPException(status_code=400, detail="This stall has been closed by an admin and can't be reactivated here. Please contact support.")
    merchant.is_active = not merchant.is_active
    await db.commit()
    await db.refresh(merchant)
    return {
        "message": f"Your stall is now {'visible to customers.' if merchant.is_active else 'paused and hidden from customers.'}",
        "is_active": merchant.is_active,
    }


@app.delete("/admin/merchants/{merchant_id}")
async def admin_delete_merchant(
    merchant_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if current_user.role != "admin":
        raise HTTPException(status_code=403, detail="Admin privileges required.")
    merchant = await db.get(Merchant, merchant_id)
    if not merchant:
        raise HTTPException(status_code=404, detail="Merchant not found.")
    # Closing a vendor never purges it from the database — it's always just hidden.
    # A vendor may come back one day, and order history has to stay intact either way.
    try:
        merchant.is_active = False
        merchant.is_deleted = True
        await db.execute(update(MenuItem).where(MenuItem.merchant_id == merchant_id).values(is_available=False))
        await db.execute(EventMerchant.__table__.delete().where(EventMerchant.merchant_id == merchant_id))
        await log_admin_action(
            db, current_user, "merchant.close",
            f"Closed stall '{merchant.name}' (hidden from the vendors list, all its menu items disabled)",
            target_type="merchant", target_id=merchant.id, target_label=merchant.name,
        )
        await db.commit()
        return {"message": "This stall has been closed and removed from the vendors list. It's still available under the Closed tab.", "closed": True}
    except Exception:
        await db.rollback()
        logger.exception("Database error in admin merchant close")
        raise HTTPException(status_code=400, detail="Something went wrong. Please try again.")


@app.patch("/admin/menu-items/{item_id}/approval")
async def admin_approve_menu_item(
    item_id: UUID,
    payload: MenuItemApproval,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if current_user.role != "admin":
        raise HTTPException(status_code=403, detail="Admin privileges required.")
    item = await db.get(MenuItem, item_id)
    if not item:
        raise HTTPException(status_code=404, detail="Menu item not found.")
    item.approval_status = payload.approval_status
    item.is_available = payload.approval_status == "approved"
    try:
        await log_admin_action(
            db, current_user, "menu_item.approval",
            f"Set '{item.name}' to {payload.approval_status}",
            target_type="menu_item", target_id=item.id, target_label=item.name,
        )
        await db.commit()
        await db.refresh(item)
        return {"message": f"Menu item {payload.approval_status}.", "id": str(item.id), "approval_status": payload.approval_status}
    except Exception as e:
        await db.rollback()
        logger.exception("Database error in admin menu item approval")
        raise HTTPException(status_code=400, detail="Something went wrong. Please try again.")


@app.delete("/admin/menu-items/{item_id}")
async def admin_delete_menu_item(
    item_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if current_user.role != "admin":
        raise HTTPException(status_code=403, detail="Admin privileges required.")
    item = await db.get(MenuItem, item_id)
    if not item:
        raise HTTPException(status_code=404, detail="Menu item not found.")
    used = (await db.execute(select(func.count(OrderItem.id)).where(OrderItem.menu_item_id == item.id))).scalar_one()
    has_planning_history = (await db.execute(select(func.count(DailyFoodLog.id)).where(DailyFoodLog.menu_item_id == item.id))).scalar_one()
    has_stock_limit = (await db.execute(select(func.count(DailyItemStock.id)).where(DailyItemStock.menu_item_id == item.id))).scalar_one()
    has_surplus_offer = (await db.execute(select(func.count(SurplusOffer.id)).where(SurplusOffer.menu_item_id == item.id))).scalar_one()
    has_promotion = (await db.execute(select(Promotion.id).where(Promotion.menu_item_id == item.id).limit(1))).first()
    if used or has_promotion or has_planning_history or has_stock_limit or has_surplus_offer:
        item.is_available = False
        await log_admin_action(
            db, current_user, "menu_item.hide",
            f"Hid '{item.name}' (has order/planning history, so it couldn't be fully deleted)",
            target_type="menu_item", target_id=item.id, target_label=item.name,
        )
        await db.commit()
        return {"message": "This item has order or planning records, so it was hidden instead of deleted.", "hidden": True}
    try:
        item_name = item.name
        await db.delete(item)
        await log_admin_action(
            db, current_user, "menu_item.delete",
            f"Deleted menu item '{item_name}'",
            target_type="menu_item", target_id=item_id, target_label=item_name,
        )
        await db.commit()
        return {"message": "Menu item deleted."}
    except Exception as e:
        await db.rollback()
        logger.exception("Database error in admin menu item delete")
        raise HTTPException(status_code=400, detail="Something went wrong. Please try again.")


@app.delete("/admin/pickup-slots/{slot_id}")
async def admin_delete_pickup_slot(
    slot_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if current_user.role != "admin":
        raise HTTPException(status_code=403, detail="Admin privileges required.")
    slot = await db.get(PickupSlot, slot_id)
    if not slot:
        raise HTTPException(status_code=404, detail="Pickup slot not found.")
    await expire_stale_drafts(db)
    active_orders = (await db.execute(
        select(func.count(Order.id)).where(
            Order.pickup_slot_id == slot.id,
            Order.status.notin_(TERMINAL_ORDER_STATUSES),
        )
    )).scalar_one()
    if active_orders:
        raise HTTPException(status_code=400, detail="This pickup slot still has active orders.")
    try:
        linked_orders = await db.execute(select(Order).where(Order.pickup_slot_id == slot_id))
        for order in linked_orders.scalars().all():
            order.pickup_slot_id = None
        await db.flush()
        slot_time, slot_merchant_id = slot.time_slot, slot.merchant_id
        await db.delete(slot)
        await log_admin_action(
            db, current_user, "pickup_slot.delete",
            f"Deleted pickup slot at {slot_time.isoformat() if slot_time else slot_id}",
            target_type="pickup_slot", target_id=slot_id, target_label=str(slot_merchant_id),
        )
        await db.commit()
        return {"message": "Pickup slot deleted. Completed order history was preserved."}
    except Exception as e:
        await db.rollback()
        logger.exception("Database error in admin pickup slot delete")
        raise HTTPException(status_code=400, detail="Something went wrong. Please try again.")


@app.put("/admin/merchants/reorder")
async def admin_reorder_merchants(
    payload: MerchantOrderUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if current_user.role != "admin":
        raise HTTPException(status_code=403, detail="Admin privileges required.")
    try:
        for index, merchant_id in enumerate(payload.ordered_ids):
            merchant = await db.get(Merchant, merchant_id)
            if merchant:
                setattr(merchant, "display_order", index)
        await log_admin_action(
            db, current_user, "merchant.reorder",
            f"Reordered {len(payload.ordered_ids)} vendors on the vendors list",
            target_type="merchant", details={"ordered_ids": [str(i) for i in payload.ordered_ids]},
        )
        await db.commit()
        return {"message": "Merchant display order updated."}
    except Exception as e:
        await db.rollback()
        logger.exception("Database error in admin merchant reorder")
        raise HTTPException(status_code=400, detail="Something went wrong. Please try again.")


@app.patch("/admin/merchants/{merchant_id}/preview")
async def admin_toggle_preview(
    merchant_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Toggle the is_preview flag for a merchant (hides them from public marketplace)."""
    if current_user.role != "admin":
        raise HTTPException(status_code=403, detail="Admin privileges required.")
    merchant = await db.get(Merchant, merchant_id)
    if not merchant:
        raise HTTPException(status_code=404, detail="Merchant not found.")
    current_val = getattr(merchant, "is_preview", False) or False
    setattr(merchant, "is_preview", not current_val)
    try:
        await log_admin_action(
            db, current_user, "merchant.hide" if merchant.is_preview else "merchant.show",
            f"{'Hid' if merchant.is_preview else 'Made visible'} stall '{merchant.name}' on the public marketplace",
            target_type="merchant", target_id=merchant.id, target_label=merchant.name,
        )
        await db.commit()
        await db.refresh(merchant)
        return {"id": str(merchant.id), "is_preview": getattr(merchant, "is_preview", False)}
    except Exception as e:
        await db.rollback()
        logger.exception("Database error in admin merchant preview toggle")
        raise HTTPException(status_code=400, detail="Something went wrong. Please try again.")


@app.get("/admin/merchants/ordered")
async def admin_list_merchants_ordered(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if current_user.role != "admin":
        raise HTTPException(status_code=403, detail="Admin privileges required.")
    from sqlalchemy import text as sql_text
    rows = (await db.execute(
        select(Merchant, User)
        .join(User, Merchant.user_id == User.id)
        .where(Merchant.name != "--")
        .where(Merchant.name != "")
        .order_by(sql_text("merchants.display_order ASC NULLS LAST"), Merchant.name)
    )).all()
    return [
        {
            "id": str(m.id),
            "name": m.name,
            "location": m.location,
            "description": m.description,
            "duitnow_qr_url": m.duitnow_qr_url,
            "is_active": m.is_active,
            "is_preview": getattr(m, "is_preview", False),
            "is_deleted": bool(getattr(m, "is_deleted", False)),
            "display_order": getattr(m, "display_order", 0),
            "owner_name": u.name,
            "email": u.email,
            "phone_number": u.phone_number,
        }
        for m, u in rows
    ]


@app.patch("/admin/events/{event_id}/banner")
async def admin_upload_event_banner(
    event_id: UUID,
    banner_file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if current_user.role != "admin":
        raise HTTPException(status_code=403, detail="Admin privileges required.")
    event = await db.get(Event, event_id)
    if not event:
        raise HTTPException(status_code=404, detail="Event not found.")
    public_url = await upload_to_supabase(banner_file, optimize_for_display=True)
    event.banner_image_url = public_url
    try:
        await log_admin_action(
            db, current_user, "event.banner_update",
            f"Updated banner image for event '{event.name}'",
            target_type="event", target_id=event.id, target_label=event.name,
        )
        await db.commit()
        await db.refresh(event)
        return {"message": "Event banner uploaded.", "banner_image_url": event.banner_image_url}
    except Exception as e:
        await db.rollback()
        logger.exception("Database error uploading event banner")
        raise HTTPException(status_code=400, detail="Something went wrong. Please try again.")


@app.patch("/admin/events/{event_id}")
async def admin_update_event(
    event_id: UUID,
    payload: EventUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if current_user.role != "admin":
        raise HTTPException(status_code=403, detail="Admin privileges required.")
    event = await db.get(Event, event_id)
    if not event:
        raise HTTPException(status_code=404, detail="Event not found.")
    if payload.name is not None:
        event.name = payload.name
    if payload.description is not None:
        event.description = payload.description
    if payload.location is not None:
        event.location = payload.location
    if payload.event_date is not None:
        event.event_date = payload.event_date
    if payload.start_time is not None:
        event.start_time = payload.start_time
    if payload.end_time is not None:
        event.end_time = payload.end_time
    if payload.event_url is not None:
        setattr(event, "event_url", payload.event_url)
    try:
        changed = [f for f in ("name", "description", "location", "event_date", "start_time", "end_time", "event_url") if getattr(payload, f, None) is not None]
        if changed:
            await log_admin_action(
                db, current_user, "event.edit",
                f"Edited {', '.join(changed)} for event '{event.name}'",
                target_type="event", target_id=event.id, target_label=event.name,
            )
        await db.commit()
        await db.refresh(event)
        return {
            "id": str(event.id),
            "name": event.name,
            "description": event.description,
            "location": event.location,
            "event_date": event.event_date,
            "start_time": event.start_time,
            "end_time": event.end_time,
            "banner_image_url": event.banner_image_url,
            "event_url": getattr(event, "event_url", None),
        }
    except Exception as e:
        await db.rollback()
        logger.exception("Database error in admin event update")
        raise HTTPException(status_code=400, detail="Something went wrong. Please try again.")


@app.get("/admin/merchants/{merchant_id}/items")
async def admin_list_menu_items(
    merchant_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if current_user.role != "admin":
        raise HTTPException(status_code=403, detail="Admin privileges required.")
    result = await db.execute(select(MenuItem).where(MenuItem.merchant_id == merchant_id))
    items = result.scalars().all()
    return [
        {
            "id": str(i.id),
            "merchant_id": str(i.merchant_id),
            "name": i.name,
            "description": i.description,
            "price": float(i.price),
            "image_url": i.image_url,
            "is_available": i.is_available,
            "approval_status": getattr(i, "approval_status", "approved"),
            "created_at": i.created_at,
        }
        for i in items
    ]


@app.get("/admin/merchants/{merchant_id}/pickup-slots")
async def admin_list_pickup_slots(
    merchant_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if current_user.role != "admin":
        raise HTTPException(status_code=403, detail="Admin privileges required.")
    result = await db.execute(select(PickupSlot).where(PickupSlot.merchant_id == merchant_id))
    slots = result.scalars().all()
    return [
        {
            "id": str(s.id),
            "merchant_id": str(s.merchant_id),
            "time_slot": s.time_slot,
            "max_capacity": s.max_capacity,
            "current_bookings": s.current_bookings,
            "is_full": s.current_bookings >= s.max_capacity,
            # So admins can tell at a glance which slots came from the weekly
            # schedule versus a one-off the merchant added by hand.
            "is_automatic": bool(getattr(s, "is_automatic", False)),
            "is_bookable": getattr(s, "is_bookable", True) is not False,
        }
        for s in slots
    ]


@app.get("/admin/merchants/{merchant_id}/pickup-schedule")
async def admin_get_pickup_schedule(
    merchant_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Read-only view of a vendor's weekly operating hours, for the admin vendor detail panel."""
    if current_user.role != "admin":
        raise HTTPException(status_code=403, detail="Admin privileges required.")
    merchant = await db.get(Merchant, merchant_id)
    if not merchant:
        raise HTTPException(status_code=404, detail="Merchant not found.")
    return merchant.pickup_schedule or default_schedule()
