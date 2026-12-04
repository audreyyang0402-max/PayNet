"""Offline assistant regressions: constraints, grounding and intent precedence."""
import unittest
import os
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://test:test@127.0.0.1/test")
import assistant


class AssistantTests(unittest.IsolatedAsyncioTestCase):
    async def test_spice_search_uses_labels_not_stall_names(self):
        rows = [(SimpleNamespace(name=name, price=price, description=description), 'Spicy Stall')
                for name, price, description in [
                    ('Curry rice', 9, '[Spiciness: Medium Spicy]'),
                    ('Plain rice', 5, '[Spiciness: Non-Spicy]'),
                    ('Unknown noodles', 6, ''),
                    ('Milk tea', 4, '[Category: Beverages | Spiciness: Medium Spicy]')]]
        db = SimpleNamespace(execute=AsyncMock(return_value=SimpleNamespace(all=lambda: rows)))
        for question in ('What are the spicy food here', 'Ada makanan pedas?', 'spicy food under RM10'):
            with self.subTest(question=question):
                reply = await assistant.answer(db, None, question)
                self.assertIn('Curry rice', reply['reply'])
                for name in ('Plain rice', 'Unknown noodles', 'Milk tea'):
                    self.assertNotIn(name, reply['reply'])
                self.assertNotIn('needs_support', reply)
        reply = await assistant.answer(db, None, 'not spicy food')
        self.assertIn('Plain rice', reply['reply'])
        self.assertNotIn('Curry rice', reply['reply'])
        reply = await assistant.answer(db, None, 'spicy food under RM3')
        self.assertIn("couldn't find", reply['reply'])
        self.assertNotIn('needs_support', reply)

    async def test_outside_topics_precede_broad_keywords(self):
        for question in ('What is the latest news about the Strait of Hormuz?',
                         'Which president is most popular?',
                         'Support my political party', 'Write my homework'):
            db = self.database()
            reply = await assistant.answer(db, None, question)
            self.assertIn('Payvolution', reply['reply'])
            self.assertNotIn('needs_support', reply)
            db.execute.assert_not_awaited()

    async def test_llm_outside_topic_does_not_fall_through_to_local_intent(self):
        with patch('assistant_llm.infer_intent', AsyncMock(return_value='out_of_scope')), \
             patch('assistant_intents.predict_intent') as local:
            reply = await assistant.answer(self.database(), None, 'Tell me a bedtime story')
        local.assert_not_called()
        self.assertNotIn('needs_support', reply)

    async def test_campus_budget_phrases_do_not_become_ingredient_filters(self):
        for question in ('Got anything affordable for lunch ah?', 'Any cheap breakfast leh?', 'Hey cheap food please'):
            with self.subTest(question=question):
                reply = await assistant.answer(self.database(), None, question)
                self.assertIn('Chicken rice', reply['reply'])
                self.assertNotIn('needs_support', reply)

    async def test_natural_dish_question_searches_live_menu(self):
        item = SimpleNamespace(name='Egg sandwich', price=5, description='')
        db = SimpleNamespace(execute=AsyncMock(return_value=SimpleNamespace(all=lambda: [(item, 'Cafe')])) )
        reply = await assistant.answer(db, None, 'What is there as sandwich')
        self.assertIn('Egg sandwich', reply['reply'])
        self.assertIn('RM5.00', reply['reply'])
        self.assertIn('Cafe', reply['reply'])

    async def test_collection_question_and_duplicate_payment(self):
        db = self.database()
        reply = await assistant.answer(db, None, 'When should I collect my lunch?')
        self.assertIn('time slot', reply['reply'])
        reply = await assistant.answer(db, None, 'The merchant charged me twice and cannot help')
        self.assertTrue(reply['needs_support'])
        self.assertIn('duplicate payment', reply['reply'])
        db.execute.assert_not_awaited()

    async def test_bello_is_a_greeting(self):
        reply = await assistant.answer(self.database(), None, 'Bello')
        self.assertIn('suggestions', reply)
        self.assertNotIn('needs_support', reply)

    async def test_public_budget_question_works_for_merchant_and_admin(self):
        for role in ("merchant", "admin", "customer"):
            reply = await assistant.answer(self.database(), SimpleNamespace(role=role), "What's cheap?")
            self.assertIn("Chicken rice", reply["reply"])
            self.assertNotIn("needs_support", reply)

    async def test_unknown_and_human_requests_need_support(self):
        for question in ("I need a human", "the screen is broken again"):
            reply = await assistant.answer(self.database(), None, question)
            self.assertTrue(reply["needs_support"])

    async def test_everyday_price_wording_returns_food_not_greeting(self):
        for question in ("What is the cheaper food", "Any inexpensive meals?", "budget-friendly food", "lowest price food"):
            with self.subTest(question=question):
                reply = await assistant.answer(self.database(), None, question)
                self.assertIn("Chicken rice", reply["reply"])
                self.assertLess(reply["reply"].index("Vegetable noodles"), reply["reply"].index("Chicken rice"))
                self.assertNotIn("needs_support", reply)

    async def test_natural_admin_requests_trigger_handoff(self):
        for question in ("Can I speak to admin?", "Can I speak to the admin?", "Can I talk to someone?", "Please contact the team", "Connect me with support", "I need an administrator"):
            for role in ("customer", "merchant"):
                with self.subTest(question=question, role=role):
                    reply = await assistant.answer(self.database(), SimpleNamespace(role=role), question)
                    self.assertTrue(reply["needs_support"])
                    self.assertNotIn("Hey there", reply["reply"])

    async def test_ordering_help_is_guidance_not_greeting_or_handoff(self):
        for question in ("Can you help me order food?", "Help me to buy food", "How can I place an order?", "I want to order food", "Could you order food for me?"):
            with self.subTest(question=question):
                reply = await assistant.answer(self.database(), None, question)
                self.assertIn("Cart", reply["reply"])
                self.assertIn("pickup slot", reply["reply"])
                self.assertEqual(reply["action"]["href"], "/")
                self.assertNotIn("needs_support", reply)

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
        reply = await assistant.answer(self.database(), None, "the screen is broken again")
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

    async def test_name_comes_from_signed_in_user(self):
        reply = await assistant.answer(self.database(), SimpleNamespace(role="customer", name="Aanandha"), "what is my name?")
        self.assertIn("Aanandha", reply["reply"])

    async def test_price_extremes(self):
        expensive = await assistant.answer(self.database(), None, "what is the most expensive food?")
        cheapest = await assistant.answer(self.database(), None, "what is the most cheapest food?")
        self.assertLess(expensive["reply"].index("Vegetable rice"), expensive["reply"].index("Vegetable noodles"))
        self.assertLess(cheapest["reply"].index("Vegetable noodles"), cheapest["reply"].index("Vegetable rice"))

    async def test_personal_totals_require_customer(self):
        for user in (None, SimpleNamespace(role="merchant")):
            db = self.database()
            reply = await assistant.answer(db, user, "how much did I spend this month?")
            self.assertEqual(reply["action"]["href"], "/login")
            db.execute.assert_not_awaited()

    async def test_monthly_spending_uses_calendar_boundary_and_owner(self):
        from datetime import datetime, timezone
        from decimal import Decimal
        db = SimpleNamespace(execute=AsyncMock(return_value=SimpleNamespace(scalar_one=lambda: Decimal("42.50"))))
        with patch.object(assistant, "datetime") as clock:
            clock.now.return_value = datetime(2026, 11, 30, 17, tzinfo=timezone.utc)
            reply = await assistant.answer(db, SimpleNamespace(role="customer", id="owner"), "how much I spend this month?")
        self.assertIn("December 2026", reply["reply"])
        self.assertIn("RM42.50", reply["reply"])
        query = db.execute.call_args.args[0].compile()
        self.assertEqual(query.params["customer_id_1"], "owner")
        start = query.params["created_at_1"]
        self.assertEqual((start.month, start.day, start.hour), (12, 1, 0))
        self.assertIn("orders.status IN", str(query))

    async def test_lifetime_order_count_scoped_to_owner(self):
        db = SimpleNamespace(execute=AsyncMock(return_value=SimpleNamespace(scalar_one=lambda: 12)))
        reply = await assistant.answer(db, SimpleNamespace(role="customer", id="owner"), "what is my total number of order that I have made before?")
        self.assertIn("12 orders", reply["reply"])
        self.assertEqual(db.execute.call_args.args[0].compile().params["customer_id_1"], "owner")


if __name__ == "__main__":
    unittest.main()
