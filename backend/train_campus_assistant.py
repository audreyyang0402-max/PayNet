"""Offline campus experiment. Evaluation never changes confidence thresholds."""
import json
from assistant_intents import ROOT, train
from train_public_assistant import canonical, evaluate


def read(name):
    return json.loads((ROOT / name).read_text(encoding='utf-8'))


def main():
    original = read('assistant_intents.json')
    campus = read('assistant_campus_train.json')
    public = read('bitext/train.json')
    training = original + campus + public
    campus_test = read('assistant_campus_test.json')
    public_test = read('bitext/test.json')
    keys = {canonical(row['text']) for row in training}
    assert not keys & {canonical(row['text']) for row in campus_test + public_test}
    # Reconstruct the previous public-data model, so repeated runs compare
    # against the same baseline even after the runtime model is updated.
    baseline = train(original + public)
    candidate = train(training)
    report = {'training_examples': len(training), 'campus_examples_added': len(campus),
              'scope': 'Synthetic intent recognition benchmark, not real conversation accuracy',
              'threshold': 0.62, 'margin': 0.15}
    for name, rows in [('campus', campus_test), ('public', public_test)]:
        report[name] = {'baseline': evaluate(rows, baseline), 'candidate': evaluate(rows, candidate)}
    safe = all(report[k]['candidate']['wrong'] <= report[k]['baseline']['wrong']
               and report[k]['candidate']['correct'] >= report[k]['baseline']['correct']
               for k in ('campus', 'public'))
    improved = report['campus']['candidate']['correct'] > report['campus']['baseline']['correct']
    report['eligible_for_activation'] = safe and improved
    (ROOT / 'assistant_campus_candidate.json').write_text(json.dumps(candidate), encoding='utf-8')
    (ROOT / 'assistant_campus_evaluation.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
