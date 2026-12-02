import random
import unittest
from datetime import datetime, timedelta, timezone

from wait_time import estimate, fit, predict_offset, slot_load, training_rows

T0 = datetime(2026, 9, 1, 12, 0, tzinfo=timezone.utc)


def _history(count: int, rule, seed: int = 3) -> list[dict]:
    """Simulated stall: several orders per lunch slot, ready time following `rule`."""
    rng = random.Random(seed)
    orders = []
    for index in range(count):
        day = index // 6
        slot = T0 + timedelta(days=day, minutes=15 * rng.randint(0, 5))
        created = slot - timedelta(minutes=rng.choice([5, 10, 20, 60, 180]))
        orders.append({"id": index, "status": "completed", "created_at": created,
                       "slot_time": slot, "portions": rng.randint(1, 6), "ready_at": None})
    for order in orders:
        others = [o["slot_time"] for o in orders if o["id"] != order["id"]]
        load = slot_load(order["slot_time"], others)
        lead = min((order["slot_time"] - order["created_at"]).total_seconds() / 60, 120)
        order["ready_at"] = order["slot_time"] + timedelta(minutes=rule(order["portions"], load, lead, rng))
    return orders


class SlotLoadTests(unittest.TestCase):
    def test_counts_only_orders_within_fifteen_minutes(self):
        others = [T0 - timedelta(minutes=15), T0 + timedelta(minutes=10), T0 + timedelta(minutes=16)]
        self.assertEqual(slot_load(T0, others), 2)

    def test_rejected_and_unpaid_orders_do_not_count_as_load(self):
        orders = [
            {"id": 1, "status": "completed", "created_at": T0, "slot_time": T0, "portions": 1, "ready_at": T0},
            {"id": 2, "status": "rejected", "created_at": T0, "slot_time": T0, "portions": 1, "ready_at": None},
            {"id": 3, "status": "draft", "created_at": T0, "slot_time": T0, "portions": 1, "ready_at": None},
        ]
        self.assertEqual(training_rows(orders)[0]["x"][2], 0)


class FitTests(unittest.TestCase):
    def test_no_history_uses_labelled_rule_of_thumb(self):
        model = fit([])
        self.assertEqual(model["method"], "rule_of_thumb")
        self.assertEqual(predict_offset(model, portions=2, load=1, lead_minutes=30), 0)
        self.assertGreater(predict_offset(model, portions=6, load=6, lead_minutes=30), 4)

    def test_small_history_uses_stall_median(self):
        rows = training_rows(_history(12, lambda p, l, lead, rng: 4 + rng.gauss(0, 1)))
        model = fit(rows)
        self.assertEqual(model["method"], "stall_median")
        self.assertAlmostEqual(model["median_offset"], 4, delta=1.5)

    def test_rush_hour_pattern_is_learned_and_beats_the_median(self):
        rule = lambda p, load, lead, rng: -3 + 1.5 * load + 0.8 * p - 2 * lead / 60 + rng.gauss(0, 1.5)
        model = fit(training_rows(_history(240, rule)))
        self.assertEqual(model["method"], "trained")
        self.assertLess(model["holdout_model_mae"], model["holdout_median_mae"])
        busy = predict_offset(model, portions=5, load=8, lead_minutes=10)
        quiet = predict_offset(model, portions=1, load=0, lead_minutes=120)
        self.assertGreater(busy - quiet, 10)

    def test_pure_noise_keeps_the_median(self):
        selected = 0
        for seed in range(20):
            model = fit(training_rows(_history(120, lambda p, l, lead, rng: 2 + rng.gauss(0, 4), seed=seed)))
            selected += model["method"] == "trained"
        self.assertLessEqual(selected, 3)  # an occasional false pick is tolerated, not a habit


class EstimateTests(unittest.TestCase):
    def test_finished_or_slotless_orders_get_no_estimate(self):
        model = fit([])
        self.assertIsNone(estimate(model, status="ready", slot_time=T0, created_at=T0, portions=1, load=0, now=T0))
        self.assertIsNone(estimate(model, status="preparing", slot_time=None, created_at=T0, portions=1, load=0, now=T0))

    def test_busy_slot_is_reported_late(self):
        model = {"method": "stall_median", "median_offset": 12.0, "typical_error_min": 3.0,
                 "sample_orders": 20, "coefficients": None}
        result = estimate(model, status="preparing", slot_time=T0, created_at=T0 - timedelta(hours=1),
                          portions=2, load=4, now=T0 - timedelta(minutes=30))
        self.assertEqual(result["verdict"], "late")
        self.assertEqual(result["minutes_after_slot"], 12)

    def test_overdue_order_is_never_estimated_in_the_past(self):
        model = fit([])
        now = T0 + timedelta(minutes=20)
        result = estimate(model, status="preparing", slot_time=T0, created_at=T0 - timedelta(hours=1),
                          portions=1, load=0, now=now)
        self.assertGreater(datetime.fromisoformat(result["expected_ready_at"]), now)
        self.assertEqual(result["verdict"], "late")


if __name__ == "__main__":
    unittest.main()
