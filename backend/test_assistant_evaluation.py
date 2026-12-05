import json
import unittest
from collections import Counter
from evaluate_assistant import DATA, score


class EvaluationTests(unittest.TestCase):
    def test_language_balance_and_grouped_splits(self):
        rows = json.loads(DATA.read_text(encoding='utf-8'))
        self.assertEqual(Counter(r['language'] for r in rows), {'en': 50, 'ms': 50, 'zh': 50})
        self.assertEqual(len({r['id'] for r in rows}), 150)
        for scenario in {r['scenario'] for r in rows}:
            group = [r for r in rows if r['scenario'] == scenario]
            self.assertEqual(len(group), 3)
            self.assertEqual(len({r['split'] for r in group}), 1)
        self.assertTrue(any('素食' in r['text'] for r in rows))

    def test_wrong_constraint_fails_even_if_intent_matches(self):
        result = score({'intent': 'menu_search', 'budget': 8, 'inclusive': False},
                       {'intent': 'menu_search', 'budget': 10, 'inclusive': True})
        self.assertTrue(result['intent_correct'])
        self.assertFalse(result['exact_correct'])

    def test_unnecessary_support_is_counted(self):
        self.assertTrue(score({'intent': 'menu_search'}, {'intent': 'support'})['unnecessary_support'])
