"""Reproducible external-data experiment; never replaces the runtime model."""
import csv
import hashlib
import io
import json
import re
import urllib.request
from collections import Counter, defaultdict
from assistant_intents import ROOT, train, classify

REVISION = "72ea2203180d14a416b579c657033ecd21e59a11"
BASE = f"https://raw.githubusercontent.com/bitext/customer-support-llm-chatbot-training-dataset/{REVISION}/"
MAPPING = {"place_order": "ordering_help", "track_order": "order_status",
           "check_payment_methods": "faq_payment", "check_refund_policy": "faq_refund",
           "get_refund": "faq_refund", "contact_human_agent": "support",
           "contact_customer_service": "support", "complaint": "support"}


def canonical(text):
    return " ".join(re.findall(r"[a-z]+", re.sub(r"\{\{.*?\}\}", "", text.lower())))


def evaluate(rows, model):
    counts = Counter()
    by_intent = defaultdict(Counter)
    for row in rows:
        prediction = classify(row["text"], model)
        outcome = "correct" if prediction == row["intent"] else "abstained" if prediction is None else "wrong"
        counts[outcome] += 1
        by_intent[row["intent"]][outcome] += 1
    return {"total": len(rows), **{k: counts[k] for k in ("correct", "wrong", "abstained")},
            "by_intent": dict(by_intent)}


def main():
    output = ROOT / "bitext"
    output.mkdir(exist_ok=True)
    raw = urllib.request.urlopen(BASE + "data/Bitext_Sample_Customer_Support_Training_Dataset_27K_responses-v11.csv", timeout=60).read()
    (output / "LICENSE.txt").write_bytes(urllib.request.urlopen(BASE + "LICENSE.txt", timeout=60).read())
    local = json.loads((ROOT / "assistant_intents.json").read_text())
    seen = {canonical(row["text"]) for row in local}
    groups = defaultdict(list)
    for row in csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))):
        if row["intent"] not in MAPPING:
            continue
        text = row["instruction"].strip()
        key = canonical(text)
        if not key or key in seen or len(text) > 300:
            continue
        seen.add(key)
        groups[MAPPING[row["intent"]]].append({"text": text, "intent": MAPPING[row["intent"]], "source_intent": row["intent"]})
    splits = {"train": [], "validation": [], "test": []}
    for rows in groups.values():
        rows.sort(key=lambda row: hashlib.sha256(canonical(row["text"]).encode()).hexdigest())
        for index, row in enumerate(rows[:300]):
            split = "test" if index < 45 else "validation" if index < 90 else "train"
            splits[split].append(row)
    for split, rows in splits.items():
        (output / f"{split}.json").write_text(json.dumps(rows, indent=2), encoding="utf-8")
    baseline = json.loads((output / "baseline_model.json").read_text())
    candidate = train([row for row in local if row["split"] == "train"] + splits["train"])
    # Tune only on validation; penalise wrong answers more heavily than abstention.
    trials = []
    for threshold in (0.62, 0.7, 0.8):
        for margin in (0.15, 0.25):
            candidate.update(threshold=threshold, margin=margin)
            result = evaluate(splits["validation"], candidate)
            trials.append((result["correct"] - 5 * result["wrong"], threshold, margin, result))
    _, threshold, margin, validation = max(trials, key=lambda trial: trial[0])
    candidate.update(threshold=threshold, margin=margin)
    report = {"revision": REVISION, "source_sha256": hashlib.sha256(raw).hexdigest(),
              "source": BASE, "license": "CDLA-Sharing-1.0", "counts": {k: len(v) for k,v in splits.items()},
              "baseline_test": evaluate(splits["test"], baseline),
              "candidate_test": evaluate(splits["test"], candidate),
              "validation": validation, "threshold": threshold, "margin": margin,
              "runtime_model_replaced": False}
    (output / "candidate_model.json").write_text(json.dumps(candidate), encoding="utf-8")
    (output / "evaluation.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
