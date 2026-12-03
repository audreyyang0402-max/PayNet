# Assistant intent dataset

The initial dataset contains 72 curated synthetic English examples across nine public support intents. It contains no customer records or private chat transcripts. It is a small supervised intent classifier, not a trained language model.

The runtime model now also includes 1,050 selected Bitext training questions. See `bitext/README.md` for source licensing, split methodology, results and limitations. Run `python backend/train_public_assistant.py` to rebuild and evaluate a candidate without replacing the runtime model. Running `python backend/assistant_intents.py` instead restores the original curated-only baseline. Restart the backend after replacing the model because it is loaded once per process.

Training learns word and word-pair TF-IDF weights and stores labelled example vectors. Runtime classification compares cosine similarity against examples. It accepts a result only when similarity is at least 0.62 and the lead over the next intent is at least 0.15. These are conservative initial thresholds, not calibrated probabilities.

The classifier is a fallback after explicit routing and constrained menu search. It routes to existing handlers; it does not generate prices, alter orders, or bypass permissions. Unsupported or uncertain questions use the existing support handoff. Existing role checks still govern private data.

Validation: the seven classifier smoke cases are close paraphrases and unrelated requests, not an independent accuracy benchmark. Do not report them as general model accuracy. Before expanding deployment, assemble a separate reviewed evaluation set with varied wording, typos, ambiguous questions and unsupported requests. Review false answers and unnecessary escalations by intent. Add reviewed, anonymised examples to training without copying evaluation examples or automatically ingesting support conversations.
