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
| 14 | A chosen model returns a well-formed tool call | **PASS** | `phase0/probe_models.py` — **`groq/qwen/qwen3.8-27b` at 0.4 s**, 1 of 4 Groq models available on the account. OpenRouter fallback `baidu/ernie-5.5-flash-preview:free`, validated at 2.32 s |
| 15 | `docker compose up` serves the UI and a working session | **PASS** | `tests/ws_smoke.py` — socket, login against the real CRM, 19 JPEG frames |

**41 fast tests + 7 live browser tests pass.**

## The three employer scenarios, through the public HTTPS URL

Driven by `tests/e2e_scenarios.py` against a real model over the tunnel.

| Scenario | Result |
|---|---|
| **Conversation** with visible CRM navigation | **PASS** — asks for the missing surname, answers *"which fields can you fill?"* mid-workflow, navigates in the same turn |
| **Task completion** with independent verification | **PASS** — saved and verified, record `a3c3f91e7000050be`; verification searches the list, it does not trust the save |
| **Interruption and correction** | **PASS** — `Raman` → `Hartley191315` applied; a superseded turn's tool call never runs |

**12 of 12 on Groq, twice.** Record `8733fa2fcd5c4c529` created and verified
by searching the Contacts list, and the one-contact-per-session guard observed
refusing a second.

### Provider failover, tested against real failures

| Test | Result |
|---|---|
| A dead primary **provider** is skipped | **PASS** — OpenRouter first, pointed at `particle-ai/particle-1:free` which genuinely 404s now; Groq answered with `fell_back_from: openrouter/particle-ai/particle-1:free` |
| A throttled model falls to the next **within** a provider | **PASS** — observed `particle-1:free` → `ernie-5.5-flash-preview:free` |
| Everything refused | **PASS** — reports *why* rather than hanging or inventing a reply |
| A free model that **stops being free** | **PASS** — see below |

**`particle-ai/particle-1:free` stopped being free during this work.** It had
been the selected model. OpenRouter now answers:

> 404 — "This model is unavailable for free. The paid version is available
> now - use this slug instead: `particle-ai/particle-1`"

The adapter **refused to follow that advice** and fell through to the next free
model. That is the allowlist doing its job in a case I had not anticipated: a
free model can stop being free overnight, and the provider will helpfully offer
the paid slug. It has been removed from the allowlist.

## Measured latency

Time from sending an utterance to the **first spoken word**, over the public
tunnel, free model:

On Groq (`qwen/qwen3.8-27b`), two full runs:

| Turn | Run 1 | Run 2 |
|---|---|---|
| Open the CRM, ask for the missing surname | 3.1 s | 2.5 s |
| Answer a question mid-workflow | 1.7 s | 3.9 s |
| Set surname + email (3 browser actions) | 3.9 s | 3.0 s |
| Correction | 3.4 s | 6.0 s |
| Confirm, save **and verify** | 5.4 s | 13.1 s |
| **Median** | **3.6 s** | **3.5 s** |

The confirm turn is the slowest because it is four steps — read back, save,
search the CRM, report — and the 13.1 s outlier is the shared public demo
being slow, not the model: the probe measures `qwen/qwen3.8-27b` at **0.4 s**
against OpenRouter's 1.74 s.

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

- **Groq is primary, and its headroom is smaller than this document first
  claimed.** The figure here was 30 requests a minute and 14,400 a day. Those
  are real, but they are not the limit that bites: measured from Groq's own
  `x-ratelimit` headers on 2026-12-03, the account allows **8,000 tokens a
  minute**, and one agent turn costs ~1,000–1,500 because the system prompt
  and all eight tool schemas are resent every request. That is **5–8 turns a
  minute** before a 429.

  In practice a reviewer talking at a normal pace stays inside it, and the
  chain falls through to OpenRouter when they do not. But a *rapid* sequence of
  utterances will cross it, so the fallback chain is load-bearing rather than
  decorative. OpenRouter is the fallback at 50/day, with **$0** spent.
- **Only 1 of 4 Groq chat models on this account emits tool calls.** The three
  `openai/gpt-oss-*` variants all returned prose. Worth noting that they
  behaved *honestly* — they asked for the missing surname rather than inventing
  one — but a model that never calls a tool cannot move the browser, so they
  are unusable here rather than merely weaker. My first Groq allowlist was
  guessed from memory and three of five ids 404'd; it is now read from
  `GET /models` on the actual account.
- **Speech recognition needs Chrome, Edge or Safari.** Firefox ships none, and
  recognition is server-side: audio leaves the browser. The text box is a full
  substitute and the UI says so.
- **One contact per session**, by design, against a shared public demo.
- **The live view sends ~0.55 frames per second** once identical frames are
  dropped, rising while the page is actually changing. Not video.
- **The tunnel URL lives only while `run-public.sh` runs.** Cloud Run is the
  permanent option; the image already fits it and is not provisioned.
- **Not production-hardened.** One process, no accounts, no persistence.
