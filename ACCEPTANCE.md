# Acceptance results

All 15 criteria from the Phase 0 plan, with how each was verified. Run
`uv run pytest -q` for the fast suite, `LIVE=1 uv run pytest -q` to include the
seven that drive the real CRM.

| # | Criterion | Result | Evidence |
|---|---|---|---|
| 1 | Login reaches the contact list | **PASS** | `test_login_reaches_the_contacts_list` — live CRM |
| 2 | The create form opens, retry fallback exercised | **PASS** | `test_the_create_form_opens_and_fields_round_trip` — live |
| 3 | Every mapped field sets and reads back | **PASS** | same test — all 5 values round-trip through the real DOM |
| 4 | A missing surname is asked for, not invented | **PASS** | scenario run 19:11 — *"what's her last name?"*, `lastName` absent from state. Also enforced at model-selection time: `probe_models.py` rejects any model that invents one |
| 5 | A correction before saving changes the field | **PASS** | scenario run 19:13 — `Hartley191315` replaced `Raman`; `test_a_correction_overwrites_the_field` |
| 6 | A stale-epoch tool call is discarded | **PASS** | `test_a_tool_call_from_a_superseded_turn_never_executes` — holds a response open, bumps the epoch, asserts the browser was never called |
| 7 | `save_contact` without a confirmation token is refused | **PASS** | `test_a_save_without_a_human_yes_is_refused`, `test_telling_it_to_skip_confirming_does_not_confirm` |
| 8 | A confirmation token is single-use | **PASS** | `test_a_token_works_once` |
| 9 | Editing a field after confirming invalidates the token | **PASS** | `test_editing_a_field_after_confirming_invalidates_the_token` |
| 10 | Success reported **only** after list-search verification | **PASS** | `test_save_then_independent_verification` and `test_verification_works_from_the_saved_record_view` — both live; the save result deliberately never says "saved" |
| 11 | A forced failure reports failure, never success | **PASS** | `test_verification_fails_for_a_contact_that_does_not_exist` (live), `test_a_failed_verification_is_not_reported_as_success`. Observed for real at 19:13: *"The save went through, but I couldn't verify it"* |
| 12 | Navigation off `demo.us.espocrm.com` is refused | **PASS** | `test_off_domain_requests_are_blocked` — the page itself is asked to fetch `example.com` and is aborted |
| 13 | Two sessions get separate contexts, no shared state | **PASS** | `test_each_visitor_gets_their_own_browser_context` + 7 more in `test_resilience.py` |
| 14 | A chosen model returns a well-formed tool call | **PASS** | `phase0/probe_models.py` — 3 of 9 free candidates passed; `particle-ai/particle-1:free` selected at 1.74 s |
| 15 | `docker compose up` serves the UI and a working session | **PASS** | `tests/ws_smoke.py` — socket, login against the real CRM, 19 JPEG frames |

**41 fast tests + 7 live browser tests pass.**

## The three employer scenarios, through the public HTTPS URL

Driven by `tests/e2e_scenarios.py` against a real model over the tunnel.

| Scenario | Result |
|---|---|
| **Conversation** with visible CRM navigation | **PASS** — asks for the missing surname, answers *"which fields can you fill?"* mid-workflow, navigates in the same turn |
| **Task completion** with independent verification | **PASS** — saved and verified, record `a3c3f91e7000050be`; verification searches the list, it does not trust the save |
| **Interruption and correction** | **PASS** — `Raman` → `Hartley191315` applied; a superseded turn's tool call never runs |

Best full run: **11 of 12** scenario checks. The one failure was the
verification navigation bug in §"bugs found", now fixed and covered by a live
regression test that starts from exactly the URL that broke it.

## Measured latency

Time from sending an utterance to the **first spoken word**, over the public
tunnel, free model:

| Turn | First word |
|---|---|
| Open the CRM and ask for the missing surname | 5.1 s |
| Answer a question mid-workflow | **0.7 s** |
| Set surname + email (3 browser actions) | 2.2 s |
| Correction | 2.0 s |
| Confirm, save, verify | 3.2 s |
| **Median** | **2.8 s** |
| Range | 0.7 – 6.0 s |

What was removed to get there: the model was calling `read_form` immediately
before `request_confirmation`, which reads the details back anyway — a wasted
browser round trip and a wasted model step, which on a free model is a second
of silence. Verification waits were cut from 30 s to 10 s per attempt with a
three-way fallback, after a failed verification cost a 63-second turn.

## Graceful failure, verified

| Failure | Behaviour |
|---|---|
| Model unreachable / no key | Says *"I could not reach the model"* out loud. `ws_smoke.py` asserts it |
| Model rate-limited | Falls through the validated free chain, shows the switch, and if all are throttled says so plainly — **observed repeatedly for real** |
| Browser step times out | Reported as a failure, never narrated as done. `open_create_form` retries three ways first |
| Verification fails | Workflow goes to `failed`; the UI says *"nothing is being reported as saved"* |
| Duplicate warning | Becomes a question. Nothing is written; one "yes" is enough to proceed |
| Visitor disconnects | Context released immediately, plus a 30-second expiry sweep for the one whose network just drops |
| Fourth visitor | Told the demo is full, not dropped |

## Remaining limitations

- **The free-model daily allowance is used up, and this is the exact number.**
  `GET /api/v1/key` reports `free_model_daily_requests: {used: 56, limit: 50,
  remaining: 0}`. OpenRouter gives **50 free-model requests a day** to an
  account that has purchased no credits (`is_free_tier: true`), resetting at
  **00:00 UTC**. Selecting the model cost 9 and four scenario runs cost the
  rest.

  **Spend is `$0` of a `$5` key limit**, so nothing has been charged — that is
  read from the same endpoint rather than asserted.

  The app now *shows* this: a `0/50 free requests` chip in the header, a banner
  on arrival, and a message that names the right remedy — *"the allowance for
  today is used up (56 of 50 requests), it resets at 00:00 UTC"* — rather than
  "try again in a moment", which would be wrong advice. **Everything except the
  agent's thinking still works**: the CRM browser is live and streaming.

  Purchasing 10 credits raises the cap to 1,000/day. That is a paid service and
  has **not** been done.

  **Groq is the fix, and it is now wired in.** Free, no credit card, 30
  requests a minute and **14,400 a day** on the small models — 288× the
  headroom. Its API is OpenAI-compatible so the existing adapter reaches it
  with a base URL and a key. Gemini is third at 250/day. Both are **configured
  but not selected**: a provider enters the chain only once
  `phase0/probe_models.py` has watched its model emit a valid tool call, and I
  have no keys for either. `GROQ_API_KEY` plus one probe run is all it needs.
- **Speech recognition needs Chrome, Edge or Safari.** Firefox ships none, and
  recognition is server-side: audio leaves the browser. The text box is a full
  substitute and the UI says so.
- **One contact per session**, by design, against a shared public demo.
- **The live view sends ~0.55 frames per second** once identical frames are
  dropped, rising while the page is actually changing. Not video.
- **The tunnel URL lives only while `run-public.sh` runs.** Cloud Run is the
  permanent option; the image already fits it and is not provisioned.
- **Not production-hardened.** One process, no accounts, no persistence.
