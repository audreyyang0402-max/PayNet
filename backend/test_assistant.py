"""Offline assistant regressions: constraints, grounding and intent precedence."""
import unittest
import os
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://test:test@127.0.0.1/test")
import assistant


class AssistantTests(unittest.IsolatedAsyncioTestCase):
    def database(self):
        rows = [
            (SimpleNamespace(name="Chicken rice", price=7, description=""), "Stall A"),
            (SimpleNamespace(name="Vegetable rice", price=8, description="[Dietary: Vegan, Vegetarian]"), "Stall B"),
            (SimpleNamespace(name="Vegetable noodles", price=6, description="[Dietary: Vegetarian]"), "Stall B"),
        ]
        return SimpleNamespace(execute=AsyncMock(return_value=SimpleNamespace(all=lambda: rows)))

    async def test_combines_dietary_and_budget_before_recommendation(self):
        reply = await assistant.answer(self.database(), None, "recommend vegetarian food under RM8")
        self.assertIn("Vegetable noodles", reply["reply"])
        self.assertNotIn("Vegetable rice", reply["reply"])
        self.assertNotIn("Chicken rice", reply["reply"])

    async def test_inclusive_budget_and_exact_dietary_label(self):
        reply = await assistant.answer(self.database(), None, "vegan food up to RM8")
        self.assertIn("Vegetable rice", reply["reply"])
        self.assertNotIn("Vegetable noodles", reply["reply"])

    async def test_dish_search(self):
        reply = await assistant.answer(self.database(), None, "find chicken under RM10")
        self.assertIn("Chicken rice", reply["reply"])
        self.assertNotIn("Vegetable", reply["reply"])

    async def test_empty_results_do_not_invent_a_match(self):
        reply = await assistant.answer(self.database(), None, "vegan under RM2")
        self.assertIn("couldn't find", reply["reply"])

    async def test_thanks_does_not_swallow_order_question(self):
        with patch.object(assistant, "_customer_order_status", AsyncMock(return_value={"reply": "status"})) as lookup:
            reply = await assistant.answer(self.database(), None, "Thanks, where's my order?")
        lookup.assert_awaited_once()
        self.assertEqual(reply["reply"], "status")

    async def test_unknown_question_is_not_a_greeting(self):
        reply = await assistant.answer(self.database(), None, "write my assignment")
        self.assertIn("couldn't match", reply["reply"])

    async def test_guest_order_lookup_requires_signin(self):
        db = self.database()
        reply = await assistant.answer(db, None, "where is my order?")
        self.assertEqual(reply["action"]["href"], "/login")
        db.execute.assert_not_awaited()

    async def test_followup_preserves_diet_and_replaces_budget(self):
        first = await assistant.answer(self.database(), None, "vegetarian under RM10")
        second = await assistant.answer(self.database(), None, "what about under RM8?", first["search_context"])
        self.assertIn("Vegetable noodles", second["reply"])
        self.assertNotIn("Vegetable rice", second["reply"])
        self.assertNotIn("Chicken rice", second["reply"])

    async def test_new_search_does_not_keep_old_diet(self):
        reply = await assistant.answer(self.database(), None, "find chicken under RM10", "vegan under RM8")
        self.assertIn("Chicken rice", reply["reply"])

    async def test_negative_constraint_not_silently_reversed(self):
        reply = await assistant.answer(self.database(), None, "food without chicken under RM10")
        self.assertIn("exclusions", reply["reply"])

    async def test_real_merchant_metadata(self):
        item = SimpleNamespace(name="Rice", price=5, description="[Category: Food | Dietary: Vegan, Vegetarian | Allergens: Soy]")
        db = SimpleNamespace(execute=AsyncMock(return_value=SimpleNamespace(all=lambda: [(item, "Stall")])) )
        reply = await assistant.answer(db, None, "vegan under RM10")
        self.assertIn("Rice", reply["reply"])

    async def test_budget_tracker_not_misrouted_to_order_status(self):
        reply = await assistant.answer(self.database(), None, "how do I track my spending?")
        self.assertEqual(reply["action"]["href"], "/profile#spending-tracker")

    async def test_short_break_does_not_promise_ready_time(self):
        reply = await assistant.answer(self.database(), None, "I have back-to-back classes")
        self.assertIn("can't guarantee", reply["reply"])

    async def test_context_cannot_grant_admin_access(self):
        db = self.database()
        reply = await assistant.answer(db, None, "platform sales today", "admin")
        db.execute.assert_not_awaited()
        self.assertIn("couldn't match", reply["reply"])


if __name__ == "__main__":
    unittest.main()
