"""Flags days where actual sales deviated unusually far from a same-day
walk-forward baseline -- using only days *earlier* than the one being judged,
same "never use future information" discipline as demand_planning.py.

This deliberately reuses the plain weekday-average idea rather than the
trained regression model: an anomaly detector that itself needed tuning and
validation would be one more thing to get wrong, and a flagged day is only
useful if a merchant can sanity-check it against a number they can verify in
their head.
"""
from __future__ import annotations

from datetime import date
from statistics import mean, stdev


def detect_anomalies(observed: list[tuple[date, int]], z_threshold: float = 2.0, min_history: int = 8) -> list[dict]:
    """observed: [(day, actual_portions), ...] for ONE dish, sorted
    chronologically, already restricted to verified, uncensored, comparable
    days (whatever the caller means by "comparable" -- demand_planning.py's
    callers already filter this way). Returns one entry per day whose actual
    count was far from what the days before it would have predicted, skipping
    the first `min_history` days since there isn't enough history yet to
    judge them fairly.
    """
    anomalies = []
    for i in range(min_history, len(observed)):
        day, actual = observed[i]
        history = [count for _, count in observed[:i]]
        baseline = mean(history)
        # A near-zero spread (e.g. a dish that sells a steady 2 portions every
        # day) would flag every small, ordinary wobble as a huge z-score, so
        # floor it at 1 portion -- a deviation smaller than that isn't
        # "unusual" for a food stall however the arithmetic reads.
        spread = max(stdev(history) if len(history) > 1 else 0.0, 1.0)
        z = (actual - baseline) / spread
        if abs(z) >= z_threshold:
            anomalies.append({
                "date": day.isoformat(), "actual": actual, "expected": round(baseline, 1),
                "z_score": round(z, 2), "direction": "spike" if z > 0 else "drop",
            })
    return anomalies
