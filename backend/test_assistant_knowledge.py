import os
os.environ.setdefault('DATABASE_URL', 'postgresql+asyncpg://test:test@localhost/test')
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
import assistant
from assistant_knowledge import KnowledgeLookup, lookup


class KnowledgeTests(unittest.IsolatedAsyncioTestCase):
    def database(self, rows):
        return SimpleNamespace(execute=AsyncMock(return_value=SimpleNamespace(all=lambda: rows)))

    async def test_story_and_credits_work_without_provider(self):
        for question, expected in [('What is Payvolution', 'click-and-collect'),
                                   ('Who built Payvolution?', 'Aanandha James & Yang Wen Chin'),
                                   ('Who built you?', 'Aanandha James & Yang Wen Chin'),
                                   ('Who are you?', 'Payvolution assistant')]:
            db = self.database([])
            with patch('assistant_llm.infer_intent') as provider:
                reply = await assistant.answer(db, None, question)
            self.assertIn(expected, reply['reply'])
            self.assertNotIn('needs_support', reply)
            provider.assert_not_called()
            db.execute.assert_not_awaited()

    async def test_merchant_description_hours_and_closures(self):
        db = self.database([('Cafe A', 'Family cafe. Open weekdays.', 'Boulevard', {
            'enabled': True, 'paused': True, 'days': [{'weekday': 0, 'opens': '09:00', 'closes': '17:00'}],
            'closed_dates': ['2026-12-25']})])
        reply = await lookup(db, KnowledgeLookup(intent='knowledge_lookup', topic='merchant', target='Cafe A'))
        for text in ('Family cafe', 'Boulevard', 'Mon 09:00', 'paused', '2026-12-25', 'do not guarantee'):
            self.assertIn(text, reply['reply'])
        sql = str(db.execute.call_args.args[0].compile())
        for clause in ('is_active IS true', 'is_deleted IS false', 'is_preview IS NOT true'):
            self.assertIn(clause, sql)
        self.assertNotIn('user_id', sql)
        self.assertNotIn('duitnow_qr_url', sql)

    async def test_ingredients_are_quoted_from_merchant_description(self):
        db = self.database([('Curry rice', 'Rice, curry, egg', 8, False, 'Cafe A')])
        reply = await lookup(db, KnowledgeLookup(intent='knowledge_lookup', topic='dish', target='Curry rice'))
        self.assertIn('Rice, curry, egg', reply['reply'])
        self.assertIn('Sold out', reply['reply'])
        self.assertIn('Confirm allergies', reply['reply'])
        self.assertIn('approval_status', str(db.execute.call_args.args[0]))

    async def test_missing_or_ambiguous_target_clarifies(self):
        for rows in ([], [('Rice', '', 5, True, 'Cafe A'), ('Rice', '', 6, True, 'Cafe B')]):
            reply = await lookup(self.database(rows), KnowledgeLookup(intent='knowledge_lookup', topic='dish', target='Rice'))
            self.assertNotIn('needs_support', reply)
            self.assertNotIn('RM', reply['reply'])

    async def test_missing_description_does_not_invent_ingredients(self):
        reply = await lookup(self.database([('Soup', None, 4, True, 'Cafe')]),
                             KnowledgeLookup(intent='knowledge_lookup', topic='dish', target='Soup'))
        self.assertIn('No description or ingredient list', reply['reply'])

    async def test_model_plan_routes_to_public_lookup(self):
        plan = KnowledgeLookup(intent='knowledge_lookup', topic='merchant', target='Cafe A')
        with patch('assistant_llm.infer_intent', AsyncMock(return_value=plan)):
            reply = await assistant.answer(self.database([('Cafe A', 'Bio', 'Campus', None)]), None,
                                           'Tell me about Cafe A')
        self.assertIn('Bio', reply['reply'])
