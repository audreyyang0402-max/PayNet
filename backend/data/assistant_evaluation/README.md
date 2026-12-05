# Multilingual interpreter evaluation

150 synthetic questions: 50 English, 50 Malay and 50 simplified Chinese.
No customer transcripts, real accounts or payment records are included. Cafe A
and Tofu Bowl are fictional catalogue names. A fluent independent reviewer
should review translations and labels before using results in an FYP report.

There are 50 scenario groups with three language versions each. All versions
stay in the same split: 120 development questions and 30 reserved holdout
questions. The holdout is not used in training or prompt examples. It was
authored alongside the development set and shares task families, so it is not
an independently collected real-world test. Freeze it before prompt tuning;
do not tune against its failures and continue calling it unseen.

Coverage includes combined diets, spice, exact budget boundaries, sorting,
locations, missing targets, ordering, refunds, support, merchant intent,
knowledge queries and unrelated requests. Context-bearing cases provide an
explicit prior public entity. They test interpretation of a follow-up, not
the full persistence/UI lifecycle. Existing context unit tests cover that.

From the repository root:

```
python backend/evaluate_assistant.py --engine local --output backend/data/assistant_evaluation/local_development.json
python backend/evaluate_assistant.py --engine hosted --limit 6 --output gemini_smoke.json
python backend/evaluate_assistant.py --engine hosted --output gemini_development.json
```

Hosted mode requires the existing provider/model/key environment variables.
It does not load secrets from files, make orders, or contact admin. It sends
only synthetic questions and public synthetic references. Provider usage may
consume quota or incur charges according to the account. Requests are spaced
6.2 seconds apart; the full development set takes at least twelve minutes.
The adapter's timeout and failure cooldown still apply. Use a small smoke run
first. No hosted evaluation has been run as part of creating this dataset.

Reports include input checksum, provider/model, per-language intent correctness,
exact expected-field correctness, latency and unnecessary support selections.
List fields are order-insensitive. Extra model fields are validated by the
runtime schema. None currently combines abstention and provider unavailability;
consult safe provider diagnostics instead of assuming every None is a model
misunderstanding. Correct unknown outcomes count as correct abstentions.

The local TF-IDF model cannot output structured search plans or knowledge
lookups. Compare its `shared_intents` score with the hosted model for the nine
supported common labels. Full-task scores instead measure coverage of the
expanded contract, not a like-for-like language-model ranking. This runner
does not exercise the full assistant rule pipeline, database search, factual
answer correctness or the UI. Mocked search tests remain separate. Measure
those separately before claiming end-to-end accuracy.

Only after development is complete, evaluate the frozen holdout using
`--split holdout` and a separate output file. Keep both reports, model ID and
dataset checksum with the FYP results. Never report synthetic training-set
performance as real customer satisfaction.
