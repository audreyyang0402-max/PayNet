import json
import unittest

from assistant_intents import ROOT, classify
from train_public_assistant import canonical


class PublicDatasetTests(unittest.TestCase):
    def test_evaluation_questions_are_not_training_questions(self):
        splits = {
            name: json.loads((ROOT / 'bitext' / f'{name}.json').read_text())
            for name in ('train', 'validation', 'test')
        }
        seen = {canonical(row['text']) for row in
                json.loads((ROOT / 'assistant_intents.json').read_text())}
        for name, rows in splits.items():
            with self.subTest(split=name):
                keys = {canonical(row['text']) for row in rows}
                self.assertEqual(len(keys), len(rows))
                self.assertFalse(keys & seen)
                seen.update(keys)

    def test_candidate_declines_unsupported_actions(self):
        model = json.loads((ROOT / 'bitext/candidate_model.json').read_text())
        for question in (
            'Write a Java sorting algorithm',
            'Reset my online banking password',
            'Tell me tomorrow lottery numbers',
            'Delete another customer account',
        ):
            with self.subTest(question=question):
                self.assertIsNone(classify(question, model))
