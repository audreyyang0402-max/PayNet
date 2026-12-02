"""Smart receipt checking: flags payment receipts that look re-used, edited
or risky, so a stall looks twice before pressing "Verify & Accept".

The checker never accepts or rejects an order. It returns a risk level and
plain-language reasons; the merchant still confirms the money in their banking
app. Same rule as anomaly_detection.py: a flag is only useful if a person can
check it in a few seconds.

Signals, strongest first:
1. Reference re-use   -- the bank/DuitNow reference the customer typed was
                         already used for another order. A reference number
                         is unique per transfer, so this is close to proof.
2. Image re-use       -- SHA-256 of the screenshot file matches an earlier
                         order's receipt.
3. Payment history    -- the customer has had earlier orders rejected for an
                         invalid payment.
4. Edited image       -- EXIF says an editing app saved the file.
5. Old photo          -- the photo's own timestamp is well before the order.

Why there is no "looks similar" image matching: we tried it (dHash and
down-scaled pixel comparison, see test_receipt_check.py). Two genuine receipts
from the same banking app share one layout and differ only in a few digits,
while a WhatsApp-forwarded copy of one receipt picks up compression noise of
the same size. The two cases overlap, so a similarity score would either miss
re-use or wrongly accuse honest customers. The typed reference number does
the same job without that ambiguity.
"""
from __future__ import annotations

import hashlib
import io
import re
from datetime import datetime, timedelta
from typing import Iterable, Optional

from PIL import Image

EDITING_SOFTWARE = (
    "photoshop", "gimp", "lightroom", "snapseed", "picsart", "canva", "pixlr",
    "paint.net", "affinity", "facetune", "meitu", "photo editor", "photopea",
)
STALE_PHOTO_AFTER = timedelta(hours=24)

WEIGHTS = {
    "reference_reused": 90,
    "image_reused": 90,
    "invalid_payment_history": 25,   # per earlier rejection, capped below
    "edited_image": 45,
    "old_photo": 35,
    "no_reference": 10,
}
HISTORY_CAP = 50
HIGH_RISK = 70
MEDIUM_RISK = 30

EXIF_SOFTWARE = 0x0131
EXIF_DATETIME = 0x0132
EXIF_IFD_POINTER = 0x8769
EXIF_DATETIME_ORIGINAL = 0x9003

_REFERENCE_JUNK = re.compile(r"[^A-Z0-9]")


def normalize_reference(raw: Optional[str]) -> Optional[str]:
    """Upper-case and drop spaces, dashes and other separators so 'm10 2938-47'
    and 'M1029384 7' compare equal. Returns None for anything too short to be
    a real transfer reference."""
    if not raw:
        return None
    cleaned = _REFERENCE_JUNK.sub("", raw.upper())
    return cleaned[:40] if len(cleaned) >= 6 else None


def _exif_details(image: Image.Image) -> tuple[Optional[str], Optional[datetime]]:
    try:
        exif = image.getexif()
    except Exception:
        return None, None
    if not exif:
        return None, None
    software = exif.get(EXIF_SOFTWARE)
    taken_raw = None
    try:
        taken_raw = exif.get_ifd(EXIF_IFD_POINTER).get(EXIF_DATETIME_ORIGINAL)
    except Exception:
        pass
    taken_raw = taken_raw or exif.get(EXIF_DATETIME)
    taken = None
    if isinstance(taken_raw, str):
        try:
            taken = datetime.strptime(taken_raw.strip(), "%Y:%m:%d %H:%M:%S")
        except ValueError:
            taken = None
    return (str(software).strip() if software else None), taken


def fingerprint(image_bytes: bytes) -> dict:
    """What later checks need from one receipt image."""
    software, taken = None, None
    try:
        software, taken = _exif_details(Image.open(io.BytesIO(image_bytes)))
    except Exception:
        pass  # an unreadable header just means no EXIF signals
    return {
        "sha256": hashlib.sha256(image_bytes).hexdigest(),
        "software": software,
        "taken_at": taken,  # naive, the phone's local time (MYT for campus users)
    }


def assess(
    image: dict,
    reference: Optional[str],
    earlier_receipts: Iterable[dict],
    invalid_payment_rejections: int = 0,
    order_created_local: Optional[datetime] = None,
) -> dict:
    """image: fingerprint() of the new receipt. reference: normalize_reference()
    of what the customer typed. earlier_receipts: other orders that share this
    receipt's image hash or reference, as
    [{"order_label", "sha256", "reference", "same_customer"}], where
    order_label reads naturally after "for", e.g. "order EX-0042" or
    "an order at another stall".
    invalid_payment_rejections: the customer's earlier orders (any stall)
    rejected as invalid payment. order_created_local: naive Malaysia time.

    Returns {"risk": "low"|"medium"|"high", "score": 0-100,
             "reasons": [...], "matched_order": label or None}.
    """
    score = 0
    reasons: list[str] = []
    matched = None

    def who(row):
        return "the same customer" if row.get("same_customer") else "a different customer"

    ref_hit = image_hit = None
    for row in earlier_receipts:
        if reference and not ref_hit and row.get("reference") == reference:
            ref_hit = row
        if not image_hit and row.get("sha256") and row["sha256"] == image["sha256"]:
            image_hit = row
        if ref_hit and image_hit:
            break

    if ref_hit:
        score += WEIGHTS["reference_reused"]
        matched = ref_hit["order_label"]
        reasons.append(f"Reference {reference} was already used for {matched} by {who(ref_hit)}.")
    if image_hit:
        score += WEIGHTS["image_reused"]
        matched = matched or image_hit["order_label"]
        reasons.append(f"This exact image was already uploaded for {image_hit['order_label']} by {who(image_hit)}.")

    if invalid_payment_rejections:
        score += min(WEIGHTS["invalid_payment_history"] * invalid_payment_rejections, HISTORY_CAP)
        n = invalid_payment_rejections
        reasons.append(f"{n} earlier order{'s' if n != 1 else ''} from this customer {'were' if n != 1 else 'was'} rejected for an invalid payment.")

    software = (image.get("software") or "").lower()
    if software and any(tool in software for tool in EDITING_SOFTWARE):
        score += WEIGHTS["edited_image"]
        reasons.append(f"The image was saved by an editing app ({image['software']}).")

    taken = image.get("taken_at")
    if taken and order_created_local and order_created_local - taken > STALE_PHOTO_AFTER:
        days = (order_created_local - taken).days
        score += WEIGHTS["old_photo"]
        reasons.append(f"The photo is dated {days} day{'s' if days != 1 else ''} before this order was placed.")

    if not reference:
        score += WEIGHTS["no_reference"]
        reasons.append("The customer did not enter a reference number, so it could not be checked for re-use.")

    score = min(score, 100)
    risk = "high" if score >= HIGH_RISK else "medium" if score >= MEDIUM_RISK else "low"
    if risk == "low" and reference and not reasons:
        reasons.append("No re-use or editing signs found.")
    return {"risk": risk, "score": score, "reasons": reasons, "matched_order": matched}
