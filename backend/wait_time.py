"""Pickup wait-time prediction: "will my food be ready when I reach the stall?"

Orders here are booked into pickup slots, so the useful question is not "how
long does a plate of nasi lemak take" but "how far from the booked slot time
will this order actually be ready". The target is therefore

    offset = ready_at - slot_time   (minutes; negative = ready early)

learned per stall from its own finished orders. Three explanatory features,
all known before the food is cooked:

* portions    -- total quantity in the order (more food, more time)
* slot_load   -- the stall's other live orders booked within 15 minutes of
                 this slot (a rush hour queue)
* lead_hours  -- how far ahead the order was placed, capped at 2 hours (a
                 last-minute order gives the stall less time to prepare)

Same discipline as demand_planning.py: a small ridge regression solved by
hand, chosen only if it beats a plain median on a later chronological
validation block, then scored once on a holdout it has never seen. Without
enough history the stall's median is used, and with no history at all a
transparent rule of thumb, always labelled as such.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from statistics import mean, median
from typing import Iterable, Optional

LOAD_WINDOW = timedelta(minutes=15)
LEAD_CAP_MINUTES = 120
OFFSET_CLIP = (-30.0, 60.0)      # marked ready 3 hours early says nothing about the slot
MIN_ROWS_FOR_MEDIAN = 5
MIN_ROWS_FOR_MODEL = 30
LIVE_STATUSES = {"pending_verification", "pending", "preparing", "ready", "completed"}
ON_TRACK_TOLERANCE = 3           # minutes late that still count as "on time"


def _features(portions: int, slot_load: int, lead_minutes: float) -> tuple[float, ...]:
    lead = min(max(lead_minutes, 0.0), LEAD_CAP_MINUTES) / 60
    return (1.0, float(portions), float(slot_load), lead)


def slot_load(slot_time: datetime, other_slot_times: Iterable[datetime]) -> int:
    """How many other live orders at the same stall are booked within 15
    minutes either side of this slot."""
    return sum(1 for other in other_slot_times if abs(other - slot_time) <= LOAD_WINDOW)


def training_rows(orders: list[dict]) -> list[dict]:
    """orders: one stall's orders as dicts with id, status, created_at,
    slot_time, ready_at (or None) and portions. Returns finished orders as
    model rows, oldest first. Load is counted over every live order, finished
    or not, because the stall had to cook them all."""
    live = [o for o in orders if o["status"] in LIVE_STATUSES and o.get("slot_time")]
    rows = []
    for order in live:
        if not order.get("ready_at"):
            continue
        others = [o["slot_time"] for o in live if o["id"] != order["id"]]
        offset = (order["ready_at"] - order["slot_time"]).total_seconds() / 60
        rows.append({
            "ready_at": order["ready_at"],
            "x": _features(order["portions"], slot_load(order["slot_time"], others),
                           (order["slot_time"] - order["created_at"]).total_seconds() / 60),
            "y": min(max(offset, OFFSET_CLIP[0]), OFFSET_CLIP[1]),
        })
    rows.sort(key=lambda row: row["ready_at"])
    return rows


def _fit_ridge(rows: list[dict], penalty: float = 1.0) -> list[float]:
    size = len(rows[0]["x"])
    matrix = [[0.0] * (size + 1) for _ in range(size)]
    for row in rows:
        for i in range(size):
            matrix[i][-1] += row["x"][i] * row["y"]
            for j in range(size):
                matrix[i][j] += row["x"][i] * row["x"][j]
    for i in range(1, size):
        matrix[i][i] += penalty  # shrink the feature effects, never the intercept
    for i in range(size):
        pivot = max(range(i, size), key=lambda r: abs(matrix[r][i]))
        matrix[i], matrix[pivot] = matrix[pivot], matrix[i]
        if abs(matrix[i][i]) < 1e-10:
            raise ValueError("Not enough independent training data")
        factor = matrix[i][i]
        matrix[i] = [value / factor for value in matrix[i]]
        for r in range(size):
            if r != i:
                factor = matrix[r][i]
                matrix[r] = [left - factor * right for left, right in zip(matrix[r], matrix[i])]
    return [matrix[i][-1] for i in range(size)]


def _apply(coefficients: list[float], x: tuple[float, ...]) -> float:
    value = sum(c * v for c, v in zip(coefficients, x))
    return min(max(value, OFFSET_CLIP[0]), OFFSET_CLIP[1])


def fit(rows: list[dict]) -> dict:
    """Pick the method for one stall and report how well it did."""
    model = {"method": "rule_of_thumb", "sample_orders": len(rows), "coefficients": None,
             "median_offset": None, "typical_error_min": None,
             "validation_median_mae": None, "validation_model_mae": None,
             "holdout_median_mae": None, "holdout_model_mae": None}
    if len(rows) < MIN_ROWS_FOR_MEDIAN:
        return model
    offsets = [row["y"] for row in rows]
    model.update({"method": "stall_median", "median_offset": median(offsets),
                  "typical_error_min": mean(abs(y - median(offsets)) for y in offsets)})
    if len(rows) < MIN_ROWS_FOR_MODEL:
        return model
    block = max(5, len(rows) // 6)
    train, validation, holdout = rows[:-2 * block], rows[-2 * block:-block], rows[-block:]
    try:
        coefficients = _fit_ridge(train)
    except ValueError:
        return model
    base = median(r["y"] for r in train)
    median_mae = mean(abs(base - r["y"]) for r in validation)
    model_mae = mean(abs(_apply(coefficients, r["x"]) - r["y"]) for r in validation)
    combined = train + validation
    coefficients = _fit_ridge(combined)
    base = median(r["y"] for r in combined)
    holdout_median = mean(abs(base - r["y"]) for r in holdout)
    holdout_model = mean(abs(_apply(coefficients, r["x"]) - r["y"]) for r in holdout)
    model.update({"validation_median_mae": round(median_mae, 2), "validation_model_mae": round(model_mae, 2),
                  "holdout_median_mae": round(holdout_median, 2), "holdout_model_mae": round(holdout_model, 2)})
    # Same scaled-margin rule as demand_planning.py: the model has to beat the
    # median by a real amount (10% of the median's error, at least half a
    # minute), not by noise.
    if model_mae + max(0.5, median_mae * 0.1) < median_mae:
        model.update({"method": "trained", "coefficients": [round(c, 4) for c in _fit_ridge(rows)],
                      "typical_error_min": holdout_model})
    else:
        model["typical_error_min"] = holdout_median
    if model["typical_error_min"] is not None:
        model["typical_error_min"] = round(model["typical_error_min"], 1)
    if model["median_offset"] is not None:
        model["median_offset"] = round(model["median_offset"], 1)
    return model


def predict_offset(model: dict, portions: int, load: int, lead_minutes: float) -> float:
    """Expected minutes between the slot time and the food being ready."""
    if model["method"] == "trained":
        return _apply(model["coefficients"], _features(portions, load, lead_minutes))
    if model["method"] == "stall_median":
        return model["median_offset"]
    # No history: a busy slot (more than 2 other orders) pushes things back
    # about a minute per extra order, and big orders half a minute per portion
    # beyond 3. Deliberately simple and labelled "estimate" in the UI.
    return max(0, load - 2) * 1.0 + max(0, portions - 3) * 0.5


def estimate(model: dict, *, status: str, slot_time: datetime, created_at: datetime,
             portions: int, load: int, now: datetime) -> Optional[dict]:
    """What the customer (and the stall) see for one active order."""
    if status not in ("pending_verification", "pending", "preparing") or not slot_time:
        return None
    offset = predict_offset(model, portions, load, (slot_time - created_at).total_seconds() / 60)
    expected = slot_time + timedelta(minutes=offset)
    # Already past the expected time but still not marked ready: it can't be
    # ready in the past, so the honest answer is "a couple of minutes from now".
    if expected < now:
        expected = now + timedelta(minutes=2)
    minutes_late = round((expected - slot_time).total_seconds() / 60)
    if minutes_late <= ON_TRACK_TOLERANCE:
        verdict = "on_track"
    elif minutes_late <= 10:
        verdict = "slightly_late"
    else:
        verdict = "late"
    return {
        "expected_ready_at": expected.isoformat(),
        "minutes_after_slot": minutes_late,
        "verdict": verdict,
        "slot_load": load,
        "method": model["method"],
        "typical_error_min": model["typical_error_min"],
        "based_on_orders": model["sample_orders"],
    }
