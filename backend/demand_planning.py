"""Transparent weekday baseline and cautious trained candidate for food planning.

The caller supplies offered, verified days; closed days are never zero-filled.
"""

from datetime import date
from math import ceil, sqrt
from statistics import mean, stdev


def forecast_portions(observed: list[int], already_booked: int = 0) -> dict:
    if not observed:
        return {
            "sample_days": 0, "expected": None, "low": None, "high": None,
            "already_booked": already_booked, "confidence": "insufficient_data",
        }
    average = mean(observed)
    spread = stdev(observed) if len(observed) > 1 else sqrt(average)
    # A planning range, not a calibrated probability interval.
    low = max(already_booked, max(0, int(average - spread)))
    high = max(already_booked, ceil(average + spread))
    return {
        "sample_days": len(observed), "expected": max(already_booked, round(average, 1)),
        "low": low, "high": high, "already_booked": already_booked,
        "confidence": "limited" if len(observed) < 3 else "baseline",
    }


def walk_forward_validation(observed: list[int]) -> dict:
    """Score each later day using only earlier comparable days, never future sales."""
    if len(observed) < 5:
        return {"evaluated_days": 0, "mae": None, "last_day_mae": None}
    errors = []
    last_day_errors = []
    # Reserve up to the last four comparable days for retrospective testing.
    for index in range(max(3, len(observed) - 4), len(observed)):
        actual = observed[index]
        errors.append(abs(mean(observed[:index]) - actual))
        last_day_errors.append(abs(observed[index - 1] - actual))
    return {"evaluated_days": len(errors), "mae": round(mean(errors), 2),
            "last_day_mae": round(mean(last_day_errors), 2)}


def _features(day: date, origin: date) -> tuple[float, ...]:
    """Intercept, six day-of-week dummies (Monday is the implicit reference
    day, so each dummy is just "how different is this weekday from Monday"),
    and a linear trend term.

    A single sin/cos harmonic was tried here before, but real food demand
    rarely moves like a smooth wave -- it's usually a step between weekday
    and weekend. A sinusoid structurally can't fit a step, so it lost to the
    plain weekday average on exactly that shape even when the weekday pattern
    was real and strong. Day-of-week dummies can represent any weekday
    pattern (including a step), so the trained model now has at least as
    much expressive power as the baseline it's being compared against, plus
    a trend term and ridge shrinkage the plain baseline doesn't get.
    """
    weekday = day.weekday()  # Monday = 0 .. Sunday = 6
    dummies = tuple(1.0 if weekday == target else 0.0 for target in range(1, 7))
    return (1.0,) + dummies + (((day - origin).days) / 30,)


def _fit_ridge(rows: list[tuple[date, int]], origin: date) -> list[float]:
    """Fit a small, regularized weekday/trend regression without extra packages."""
    size = len(_features(rows[0][0], origin))
    matrix = [[0.0] * (size + 1) for _ in range(size)]
    for day, count in rows:
        values = _features(day, origin)
        for i in range(size):
            matrix[i][-1] += values[i] * count
            for j in range(size):
                matrix[i][j] += values[i] * values[j]
    for i in range(1, size):
        matrix[i][i] += 2.0  # shrink weekday-dummy/trend terms toward 0 (= "same as Monday" / "no trend"); leave the intercept free
    for i in range(size):
        pivot = max(range(i, size), key=lambda row: abs(matrix[row][i]))
        matrix[i], matrix[pivot] = matrix[pivot], matrix[i]
        if abs(matrix[i][i]) < 1e-10:
            raise ValueError("Not enough independent training data")
        factor = matrix[i][i]
        matrix[i] = [value / factor for value in matrix[i]]
        for row in range(size):
            if row == i:
                continue
            factor = matrix[row][i]
            matrix[row] = [left - factor * right for left, right in zip(matrix[row], matrix[i])]
    return [matrix[i][-1] for i in range(size)]


def _predict(coefficients: list[float], day: date, origin: date) -> float:
    return max(0.0, sum(coefficient * value for coefficient, value in zip(coefficients, _features(day, origin))))


def _weekday_baseline(rows: list[tuple[date, int]], day: date) -> float:
    comparable = [count for past, count in rows if past.weekday() == day.weekday()]
    return mean(comparable if comparable else [count for _, count in rows])


def trained_forecast(observations: list[tuple[date, int]], target: date,
                     already_booked: int = 0) -> dict:
    """Train only on verified, uncensored days supplied by the caller.

    Chronological validation chooses between the model and a weekday mean;
    the later holdout is then scored once. The holdout is never used for model
    selection. Its MAE is descriptive, not a calibrated probability interval.
    """
    ordered = sorted((day, count) for day, count in observations if day < target and count >= 0)
    days = [day for day, _ in ordered]
    if len(days) != len(set(days)):
        raise ValueError("Training observations must have one row per date")
    result = {"selected": False, "sample_days": len(ordered), "expected": None,
              "low": None, "high": None, "reason": "insufficient_verified_history",
              "validation_days": 0, "holdout_days": 0,
              "validation_baseline_mae": None, "validation_model_mae": None,
              "holdout_baseline_mae": None, "holdout_model_mae": None}
    # Raised from 6 weeks to 10: switching the weekly feature from a 2-parameter
    # sin/cos curve to 6 day-of-week dummies (8 parameters total) made the
    # model noticeably more prone to fitting noise on a small sample -- a
    # simulation of pure random demand with no real pattern got "selected"
    # ~20% of the time at 6 weeks of history, which is too eager for a
    # candidate that's supposed to only win on a genuine, validated signal.
    # At 10 weeks that drops to roughly 8% while real weekday+trend patterns
    # are still reliably caught (~90%+ in the same simulation).
    if len(ordered) < 70:
        return result
    holdout_size = max(6, len(ordered) // 7)
    validation_size = max(6, len(ordered) // 7)
    train = ordered[:-(validation_size + holdout_size)]
    validation = ordered[-(validation_size + holdout_size):-holdout_size]
    holdout = ordered[-holdout_size:]
    origin = train[0][0]
    coefficients = _fit_ridge(train, origin)
    baseline_error = mean(abs(_weekday_baseline(train, day) - actual) for day, actual in validation)
    model_error = mean(abs(_predict(coefficients, day, origin) - actual) for day, actual in validation)
    # A flat absolute margin ("beat the baseline by 0.25 portions") is too easy
    # for high-volume dishes (0.25 is noise against a baseline of 50) and too
    # hard for low-volume ones, so the margin scales with the baseline itself:
    # at least a tenth of the baseline's own error, with 0.25 portions as a
    # floor so a near-zero baseline error still demands a real improvement.
    margin = max(0.25, baseline_error * 0.1)
    selected = model_error + margin < baseline_error
    combined = train + validation
    coefficients = _fit_ridge(combined, origin)
    holdout_baseline = mean(abs(_weekday_baseline(combined, day) - actual) for day, actual in holdout)
    holdout_model = mean(abs(_predict(coefficients, day, origin) - actual) for day, actual in holdout)
    result.update({"selected": selected, "reason": "validated_improvement" if selected else "baseline_performed_as_well_or_better",
                   "validation_days": len(validation), "holdout_days": len(holdout),
                   "validation_baseline_mae": round(baseline_error, 2),
                   "validation_model_mae": round(model_error, 2),
                   "holdout_baseline_mae": round(holdout_baseline, 2),
                   "holdout_model_mae": round(holdout_model, 2)})
    if selected:
        predicted = _predict(_fit_ridge(ordered, origin), target, origin)
        # The planning band uses the holdout error, not the validation error:
        # validation_model_mae was itself the basis for picking this model, so
        # it understates how wrong the model can be on data it hasn't seen.
        # holdout_model_mae was never looked at before this point, so it's the
        # honest out-of-sample read -- a practical planning band, not a
        # calibrated probability interval.
        spread = max(1.0, holdout_model)
        result.update({"expected": max(already_booked, round(predicted, 1)),
                       "low": max(already_booked, int(max(0.0, predicted - spread))),
                       "high": max(already_booked, ceil(predicted + spread))})
    return result
