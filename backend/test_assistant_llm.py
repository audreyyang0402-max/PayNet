import json
import os
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
import assistant_llm as llm


class LLMTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, {'ASSISTANT_LLM_PROVIDER': 'groq',
            'ASSISTANT_LLM_MODEL': 'test-model', 'GROQ_API_KEY': 'test-key'}, clear=True)
        self.env.start()
        self.addCleanup(self.env.stop)
        llm._calls.clear()
        llm._blocked_until = 0

    async def call_with(self, content, message='Esok lunch kena prep berapa?'):
        client = AsyncMock()
        client.post.return_value = httpx.Response(200, request=httpx.Request('POST', 'https://test'),
            json={'choices': [{'message': {'content': json.dumps(content)}}]})
        with patch.object(llm.httpx, 'AsyncClient') as constructor:
            constructor.return_value.__aenter__.return_value = client
            result = await llm.infer_intent(message)
        return result, client

    async def test_valid_provider_response_and_minimal_payload(self):
        result, client = await self.call_with({'intent': 'merchant_prepare'})
        self.assertEqual(result, 'merchant_prepare')
        args = client.post.call_args
        self.assertEqual(args.args[0], llm.PROVIDERS['groq'][0])
        self.assertEqual(len(args.kwargs['json']['messages']), 2)

    async def test_gemini_switch(self):
        os.environ.update(ASSISTANT_LLM_PROVIDER='gemini', GEMINI_API_KEY='test-gemini')
        _, client = await self.call_with({'intent': 'popular'})
        self.assertEqual(client.post.call_args.args[0], llm.PROVIDERS['gemini'][0])

    async def test_rejects_unknown_actions_and_extra_fields(self):
        for output in ({'intent': 'delete_account'}, {'intent': 'popular', 'sql': 'select'},
                       {'intent': []}, ['support'], {'intent': 'unknown'}):
            result, _ = await self.call_with(output)
            self.assertIsNone(result)

    async def test_disabled_sensitive_and_unconfigured_make_no_request(self):
        with patch.object(llm.httpx, 'AsyncClient') as client:
            for text in ('email me at user@example.com', 'bank account 12345678', 'my password is abc'):
                self.assertIsNone(await llm.infer_intent(text))
            os.environ['ASSISTANT_LLM_PROVIDER'] = 'off'
            self.assertIsNone(await llm.infer_intent('help'))
            client.assert_not_called()

    async def test_timeout_falls_back_and_cools_down(self):
        with patch.object(llm.httpx, 'AsyncClient') as constructor:
            client = constructor.return_value.__aenter__.return_value
            client.post.side_effect = httpx.ReadTimeout('timeout')
            self.assertIsNone(await llm.infer_intent('help'))
            self.assertIsNone(await llm.infer_intent('help again'))
            client.post.assert_awaited_once()

    async def test_llm_cannot_grant_merchant_permissions(self):
        import assistant
        db = SimpleNamespace(execute=AsyncMock())
        with patch.object(llm, 'infer_intent', AsyncMock(return_value='merchant_sales')):
            reply = await assistant.answer(db, None, 'berapa jualan kedai saya')
        self.assertIn('Sign in as a merchant', reply['reply'])
        db.execute.assert_not_awaited()

    async def test_support_still_returns_confirmation_signal(self):
        import assistant
        with patch.object(llm, 'infer_intent', AsyncMock(return_value='support')):
            reply = await assistant.answer(SimpleNamespace(), None, 'saya perlukan bantuan pegawai')
        self.assertTrue(reply['needs_support'])

