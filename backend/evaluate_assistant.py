"""Evaluate intent/filter extraction. Does not connect to the production database."""
import argparse
import asyncio
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import time
from assistant_intents import predict_intent

DATA = Path(__file__).parent / 'data/assistant_evaluation/multilingual.json'
SHARED = {'ordering_help', 'value', 'popular', 'deals', 'order_status',
          'faq_pickup', 'faq_payment', 'faq_refund', 'support'}


def score(expected, actual):
    intent_ok = actual.get('intent') == expected['intent']
    mismatches = [key for key, value in expected.items()
                  if (sorted(actual.get(key, [])) != sorted(value) if isinstance(value, list)
                      else actual.get(key) != value)]
    return {'intent_correct': intent_ok, 'exact_correct': not mismatches,
            'mismatched_fields': mismatches,
            'unnecessary_support': actual.get('intent') == 'support' and expected['intent'] != 'support'}


async def run(args):
    rows = json.loads(DATA.read_text(encoding='utf-8'))
    selected = [r for r in rows if r['split'] == args.split]
    if args.limit:
        # Round-robin file order keeps language coverage for small runs.
        selected = selected[:args.limit]
    infer = None
    if args.engine == 'hosted':
        provider = os.getenv('ASSISTANT_LLM_PROVIDER', 'off')
        key_name = {'gemini': 'GEMINI_API_KEY', 'groq': 'GROQ_API_KEY'}.get(provider)
        if not key_name or not os.getenv(key_name) or not os.getenv('ASSISTANT_LLM_MODEL'):
            raise SystemExit('Configure provider, model and backend API key before hosted evaluation.')
        # Importing ORM definitions requires a URL, but no connection is created.
        os.environ.setdefault('DATABASE_URL', 'postgresql+asyncpg://test:test@localhost/test')
        from assistant_llm import infer_intent
        infer = infer_intent
    results = []
    for index, row in enumerate(selected):
        if infer and index:
            await asyncio.sleep(6.2)  # Respect the adapter's 10 calls/minute cap.
        start = time.perf_counter()
        text = row['text']
        if row.get('context'):
            text = json.dumps({'question': text, 'public_catalogue_reference': row['context']}, ensure_ascii=False)
        prediction = await infer(text) if infer else predict_intent(row['text'])
        elapsed = time.perf_counter() - start
        actual = prediction.model_dump() if hasattr(prediction, 'model_dump') else {'intent': prediction or 'unknown'}
        results.append({'id': row['id'], 'language': row['language'], 'seconds': round(elapsed, 4),
                        'shared_intent_task': row['expected']['intent'] in SHARED,
                        'actual': actual, 'abstained_or_unavailable': prediction is None,
                        **score(row['expected'], actual)})
    summaries = {}
    for language in ('all', 'en', 'ms', 'zh'):
        group = [r for r in results if language == 'all' or r['language'] == language]
        summaries[language] = {'total': len(group), **{
            name: sum(r[name] for r in group) for name in
            ('intent_correct', 'exact_correct', 'unnecessary_support', 'abstained_or_unavailable')},
            'mean_seconds': round(sum(r['seconds'] for r in group) / max(1, len(group)), 4)}
    report = {'engine': args.engine, 'split': args.split,
              'shared_intents': {'total': sum(r['shared_intent_task'] for r in results),
                                 'correct': sum(r['shared_intent_task'] and r['intent_correct'] for r in results)},
              'provider': os.getenv('ASSISTANT_LLM_PROVIDER') if infer else None,
              'model': os.getenv('ASSISTANT_LLM_MODEL') if infer else 'local TF-IDF',
              'dataset_sha256': hashlib.sha256(DATA.read_bytes()).hexdigest(),
              'limitations': 'Synthetic interpreter benchmark; not end-to-end answers, database accuracy, or a human-reviewed independent benchmark. None combines abstention and provider unavailability.',
              'summary': summaries, 'results': results}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(summaries, indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--engine', choices=['local', 'hosted'], default='local')
    parser.add_argument('--split', choices=['development', 'holdout'], default='development')
    parser.add_argument('--limit', type=int)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if args.limit is not None and args.limit < 1:
        parser.error('--limit must be positive')
    asyncio.run(run(args))
