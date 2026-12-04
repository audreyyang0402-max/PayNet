import os
os.environ.setdefault('DATABASE_URL', 'postgresql+asyncpg://test:test@localhost/test')
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from pydantic import ValidationError
import assistant
from assistant_search import MenuSearch


class MultilingualSearchTests(unittest.IsolatedAsyncioTestCase):
    def database(self):
        rows = [(SimpleNamespace(name=name, price=price, description=description), 'Cafe A')
                for name, price, description in [
                    ('Vegetable rice', 8, '[Dietary: Vegetarian | Spiciness: Non-Spicy]'),
                    ('Tofu noodles', 9, '[Dietary: Vegan, Vegetarian | Spiciness: Medium Spicy]'),
                    ('Chicken rice', 7, '[Spiciness: Non-Spicy]')]]
        return SimpleNamespace(execute=AsyncMock(return_value=SimpleNamespace(all=lambda: rows)))

    async def test_combined_constraints_in_three_languages(self):
        # Mocked extraction isolates database behaviour, not Gemini accuracy.
        for question, language in [('Spicy vegetarian food under RM10', 'en'),
                                   ('Makanan vegetarian pedas bawah RM10', 'ms'),
                                   ('有什么辣的素食低于RM10？', 'zh')]:
            plan = MenuSearch(intent='menu_search', language=language, terms=[],
                              budget=10.0, inclusive=False, dietary=['vegetarian'], spice='spicy')
            with patch('assistant_llm.infer_intent', AsyncMock(return_value=plan)):
                reply = await assistant.answer(self.database(), None, question)
            self.assertIn('Tofu noodles', reply['reply'])
            self.assertNotIn('Chicken rice', reply['reply'])
            self.assertNotIn('Vegetable rice', reply['reply'])
            self.assertNotIn('needs_support', reply)

    async def test_price_order_and_non_spicy(self):
        plan = MenuSearch(intent='menu_search', language='zh', terms=[], spice='non_spicy', sort='price_desc')
        reply = await assistant._customer_search(self.database(), plan.query_text(), plan)
        self.assertLess(reply['reply'].index('Vegetable rice'), reply['reply'].index('Chicken rice'))
        self.assertNotIn('Tofu noodles', reply['reply'])

    async def test_outside_campus_is_not_guessed(self):
        plan = MenuSearch(intent='menu_search', language='zh', terms=[], campus_scope='outside')
        db = self.database()
        reply = await assistant._customer_search(db, plan.query_text(), plan)
        self.assertIn('哪个校区', reply['reply'])
        self.assertNotIn('needs_support', reply)
        db.execute.assert_not_awaited()

    async def test_location_is_parameterised(self):
        plan = MenuSearch(intent='menu_search', language='en', terms=[], location='Monash')
        db = self.database()
        await assistant._customer_search(db, plan.query_text(), plan)
        query = db.execute.call_args.args[0].compile()
        self.assertIn('monash', query.params.values())
        self.assertIn('merchants.is_deleted IS false', str(query))

    def test_untrusted_plan_rejects_actions_and_invalid_constraints(self):
        for extra in ({'sql': 'delete'}, {'budget': -1}, {'dietary': ['safe for allergies']}, {'sort': 'sponsored'}):
            with self.assertRaises(ValidationError):
                MenuSearch(intent='menu_search', language='en', terms=[], **extra)
