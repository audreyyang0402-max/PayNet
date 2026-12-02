import unittest
from assistant_intents import predict_intent


class IntentClassifierTests(unittest.TestCase):
    def test_paraphrases_and_unrelated_requests(self):
        cases = [
            ("Walk me through placing an order please", "ordering_help"),
            ("Please escalate my issue now", "support"),
            ("Explain the collection slot please", "faq_pickup"),
            ("What special offers are available today", "deals"),
            ("Where do I upload the receipt please", "faq_payment"),
            ("write my mathematics homework", None),
            ("change my bank password", None),
        ]
        for question, expected in cases:
            with self.subTest(question=question):
                self.assertEqual(predict_intent(question), expected)
