# Optional hosted chatbot interpreter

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
