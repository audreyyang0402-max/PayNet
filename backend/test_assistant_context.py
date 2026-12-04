import os
os.environ.setdefault('DATABASE_URL', 'postgresql+asyncpg://test:test@localhost/test')
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
import assistant
from assistant_context import encode_context, decode_context
from assistant_search import MenuSearch


class ContextTests(unittest.IsolatedAsyncioTestCase):
    def database(self, rows):
        return SimpleNamespace(execute=AsyncMock(return_value=SimpleNamespace(all=lambda: rows)))

    async def test_hours_followup_in_three_languages(self):
        for question in ('What time does it open?', '这家几点营业？', 'Kedai itu buka pukul berapa?'):
            db = self.database([('Cafe A', 'Open weekdays', 'Campus', None)])
            with patch('assistant_llm.infer_intent') as provider:
                reply = await assistant.answer(db, None, question, encode_context('merchant', 'Cafe A'))
            self.assertIn('Cafe A', reply['reply'])
            self.assertEqual(decode_context(reply['search_context'])['target'], 'Cafe A')
            provider.assert_not_called()

    async def test_dish_followup_keeps_merchant(self):
        db = self.database([('Rice', 'Rice and egg', 7, True, 'Cafe A')])
        reply = await assistant.answer(db, None, 'What ingredients are in it?', encode_context('dish', 'Rice', 'Cafe A'))
        self.assertIn('Rice and egg', reply['reply'])
        self.assertIn('Cafe A', db.execute.call_args.args[0].compile().params.values())

    async def test_menu_followup_scopes_to_stall(self):
        plan = MenuSearch(intent='menu_search', language='en', terms=[], dietary=['vegetarian'])
        db = self.database([])
        with patch('assistant_llm.infer_intent', AsyncMock(return_value=plan)):
            await assistant.answer(db, None, 'Any vegetarian food there?', encode_context('merchant', 'Cafe A'))
        query = db.execute.call_args.args[0].compile()
        self.assertIn('Cafe A', query.params.values())
        self.assertIn('is_preview IS NOT true', str(query))

    async def test_new_question_does_not_inherit_stall(self):
        plan = MenuSearch(intent='menu_search', language='en', terms=[], dietary=['vegan'])
        with patch('assistant_llm.infer_intent', AsyncMock(return_value=plan)) as provider:
            await assistant.answer(self.database([]), None, 'Find vegan food', encode_context('merchant', 'Cafe A'))
        provider.assert_awaited_once_with('find vegan food')
        self.assertIsNone(plan.merchant)

    def test_context_rejects_authority_fields_and_oversize(self):
        self.assertIsNone(decode_context('{"role":"admin"}'))
        self.assertIsNone(decode_context('x' * 301))
        self.assertIsNone(decode_context('{"v":1,"topic":"merchant","target":[],"merchant":null}'))

    async def test_context_cannot_grant_private_access(self):
        with patch('assistant_llm.infer_intent', AsyncMock(return_value='merchant_sales')):
            reply = await assistant.answer(self.database([]), None, 'Show its revenue', encode_context('merchant', 'Cafe A'))
        self.assertIn('Sign in as a merchant', reply['reply'])
