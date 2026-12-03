"""Small supervised TF-IDF nearest-example intent classifier. No user data."""
import json
import math
import re
from collections import Counter
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).parent / "data"


def features(text):
    words = re.findall(r"[a-z]+", text.lower())
    return Counter(words + [f"{a}_{b}" for a, b in zip(words, words[1:])])


def vector(text, idf):
    values = {k: count * idf[k] for k, count in features(text).items() if k in idf}
    length = math.sqrt(sum(v * v for v in values.values())) or 1
    return {k: v / length for k, v in values.items()}


def train(rows):
    documents = [features(row["text"]) for row in rows]
    frequency = Counter(k for doc in documents for k in doc)
    idf = {k: math.log((1 + len(rows)) / (1 + count)) + 1 for k, count in frequency.items()}
    return {"version": 1, "idf": idf, "examples": [
        {"intent": row["intent"], "vector": vector(row["text"], idf)} for row in rows]}


def classify(text, model):
    query = vector(text, model["idf"])
    scores = {}
    for example in model["examples"]:
        score = sum(value * example["vector"].get(key, 0) for key, value in query.items())
        label = example["intent"]
        scores[label] = max(scores.get(label, 0), score)
    ranked = sorted(scores.items(), key=lambda pair: pair[1], reverse=True)
    if not ranked or ranked[0][1] < model.get("threshold", 0.62) or ranked[0][1] - ranked[1][1] < model.get("margin", 0.15):
        return None
    return ranked[0][0]


@lru_cache(maxsize=1)
def load_model():
    try:
        return json.loads((ROOT / "assistant_intent_model.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def predict_intent(text):
    model = load_model()
    return classify(text, model) if model else None


if __name__ == "__main__":
    rows = json.loads((ROOT / "assistant_intents.json").read_text(encoding="utf-8"))
    model = train([row for row in rows if row["split"] == "train"])
    (ROOT / "assistant_intent_model.json").write_text(json.dumps(model, sort_keys=True), encoding="utf-8")
    print(f"Trained on {len(rows)} labelled examples across {len(set(r['intent'] for r in rows))} intents.")
