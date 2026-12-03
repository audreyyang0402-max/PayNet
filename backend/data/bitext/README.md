# External intent training

Source: Bitext Customer Support dataset, revision
`72ea2203180d14a416b579c657033ecd21e59a11`, imported 3 December 2026.
https://github.com/bitext/customer-support-llm-chatbot-training-dataset

These are hybrid synthetic questions, not genuine campus conversations. The
selected data is distributed under CDLA-Sharing-1.0; see LICENSE.txt. Bitext is
the original data provider. We retained questions only, removed response text,
mapped eight source intents to five application intents, removed normalized
duplicates and capped each application intent at 300 questions.

The deterministic SHA-256 ordering creates 1,050 training, 225 validation and
225 test questions. Validation selects confidence thresholds; test questions
are never used for training or threshold selection. Exact normalized duplicates
cannot cross splits, but similar synthetic paraphrases can. This is not a
measurement of accuracy on real campus conversations.

Run `python backend/train_public_assistant.py` from the repository root to
reproduce the experiment. It downloads the pinned source and writes candidate
artifacts, without replacing the runtime model. The baseline is preserved in
baseline_model.json. The candidate combines the public training split with the
72 curated training examples. Public answers are never used at runtime.

The recorded held-out result is 133 correct, zero incorrect and 92 abstentions
out of 225, compared with 15 correct, 12 incorrect and 198 abstentions for the
baseline. Abstention means the classifier declines to choose an intent.
These figures measure the classifier, not the whole chatbot or human support.

The candidate has been copied to ../assistant_intent_model.json for runtime
use after regression checks. Restart the backend to reload it. Future training
runs still require reviewing the candidate before replacing the runtime model.
The evaluation report's runtime_model_replaced flag describes the experiment
script, which never performs that replacement.

Known limit: a separate 14-question campus/unsupported challenge yielded only
two recognized campus intents, eight abstentions and four correctly declined
unsupported requests, for both baseline and candidate. More reviewed local
phrasing is needed. Do not automatically ingest private support transcripts.
