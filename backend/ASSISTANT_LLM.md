# Optional hosted chatbot interpreter

## Follow-up context

Successful single-stall/dish lookups now return a bounded public reference in
the existing `search_context` response field. The widget already sends that
field on the next request and clears it with a new conversation. References
are validated as untrusted input and never carry identity or permissions.

Explicit pronoun follow-ups about hours/location or dish ingredients/price
repeat the public lookup. Multilingual menu follow-ups can use the reference
through Gemini and retain an exact stall filter. Clearly new questions do not
inherit the previous stall. Hidden/deleted stores and unapproved items remain
excluded. A reference is not a snapshot: current database values are read again.

This remembers one resolved entity, not an unlimited conversation. Multiple
matching dishes still require clarification; arbitrary pronouns, remembering
all past preferences and translating every reply are not fully supported.
The reference name may be sent to the configured provider with the current
question, subject to the same length/sensitive-input checks. No private records
or full transcripts are sent. Run `python -m unittest test_assistant_context`.

## Website knowledge

`assistant_knowledge.py` holds reviewed summaries of the published About page
and SiteFooter credits: Aanandha James & Yang Wen Chin, Payvolution Team,
Sunway College, SDS. Basic identity, story and creator questions work locally
without an API request. Keep these summaries aligned when published copy changes;
they are not an automatic crawl of every website page.

The model may request a validated public merchant or dish lookup. The backend
retrieves current names, descriptions, locations, prices, availability and recorded
weekly pickup hours, including pauses/closure dates. It excludes inactive,
deleted and preview stalls and unapproved menu items. It never retrieves account
credentials, refund details or customer records for these requests. Merchant text
is displayed as supplied, never executed or treated as model instructions.

Ambiguous or missing names ask for clarification. Descriptions are not complete
ingredient/allergen guarantees; weekly pickup hours do not prove a stall is open
right now. Knowledge replies currently use English and preserve merchant text.
General multi-turn entity resolution and full-site policy retrieval remain future
work. Run `python -m unittest test_assistant_knowledge` for focused regressions.

## Multilingual menu search

Gemini can now extract combined menu preferences in English, Malay and Chinese
as a validated MenuSearch object. This is prompt/schema integration with an
already trained model, not Gemini fine-tuning. All results are fetched by the
backend, with active-store and availability checks. Dish/store names remain
unchanged; result headings and empty-result messages use the requested language.
The model receives no database records. Raw model prose is never displayed.

Price, dietary labels, spice labels and literal location text can be combined.
There is no reliable inside/outside-campus field, so that request asks for a
location instead of guessing. General FAQs still use existing English replies.
Arbitrary multi-turn references are not yet supported; existing local search
follow-ups remain available when the interpreter abstains. Tests mock language
extraction and verify filtering; they do not demonstrate live Gemini accuracy.
Run `python -m unittest test_multilingual_search` alongside existing tests.

The adapter supports Groq and Gemini through their documented compatible chat
completion endpoints. It is disabled by default. No database migration is needed.

Configure the backend environment (Render), never NEXT_PUBLIC variables:

```
ASSISTANT_LLM_PROVIDER=gemini
ASSISTANT_LLM_MODEL=<JSON-mode-capable model available to your account>
GEMINI_API_KEY=<secret entered in Render>
```

For the optional Groq alternative, set the provider to `groq` and supply `GROQ_API_KEY` instead.
Changing providers requires only configuration and a backend restart. Set the
provider to `off` to roll back. Missing keys/model names also leave it local.
Choose a model in your provider console; model availability and quotas change.

This first stage interprets questions that explicit rules did not recognise.
It returns an allowlisted intent, not generated answers or executable tools.
Existing handlers fetch authorised data and produce answers. Admin escalation
still passes through the existing confirmation endpoint; no automatic ticket
creation or order/payment mutations were added. Existing explicit search and
rules run first, so this does not repair every search or follow-up limitation.

Only the current question is sent. We do not attach user objects, database
results, order records, receipts or chat transcripts. Obvious emails, long
numbers and credential-related inputs skip external processing, but this is
not a comprehensive personal-data detector. Users can put private information
in free text. Review provider age, privacy and data-use terms and update the
user-facing disclosure before enabling on a public campus service. Use synthetic
data for the first comparison. No provider was activated or live credentials used.

The adapter allows ten requests per minute per process, has a ten-second total
deadline and a thirty-second cooldown after errors. Multiple workers each have
their own limit; use provider quotas or a shared limiter when scaling. Provider
errors and invalid outputs fall back to the local trained classifier. No raw
provider responses, prompts or keys are logged. There is no cross-provider retry.

Run offline checks from backend:
`python -m unittest test_assistant test_assistant_intents test_public_assistant test_assistant_llm`

Provider documentation:
- https://console.groq.com/docs/openai
- https://console.groq.com/docs/structured-outputs
- https://ai.google.dev/gemini-api/docs/openai

Mocked tests verify the adapter contract, not actual model quality. Live bilingual
comparison and provider-specific model compatibility still require an API key.

## Deployment diagnostics

Provider requests log only provider name and outcome (`accepted`, `abstained`,
or `unavailable_using_local`). Failure logs include the exception type and HTTP
status, never the key, question or response body. Check Render logs after a
question that does not match an existing rule. HTTP 401/403 suggests access or
key issues; 404 may indicate an unavailable model; 429 indicates quota/rate
limits. A successful endpoint response alone does not prove Gemini was used.
Enable INFO logging for `assistant_llm` to see accepted/abstained entries.

Explicit outside-topic questions are redirected before broad keyword routing.
The hosted classifier also has an `out_of_scope` outcome, distinct from an
uncertain prediction or provider failure. This does not guarantee detection
of every paraphrase while offline. Generated opinions and arbitrary external
answers remain impossible because model prose is never returned to users.
