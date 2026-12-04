# CRM Voice Agent

**Live: https://shahzaibs-macbook-pro.tail9a9077.ts.net** — a browser is all you
need; no account, no login.

Speak to it; it drives the **real** [EspoCRM demo](https://demo.us.espocrm.com/)
in a real Chromium, fills in a contact, asks you to confirm, saves, and then
checks the CRM to see whether the contact is actually there before it tells you
anything worked.

You watch the browser while it talks.

```
┌──────────────────────┬─────────────────────────────┬──────────────────┐
│ Conversation         │ The actual browser          │ Workflow         │
│ transcript, mic,     │ live JPEG frames from       │ stage, fields,   │
│ interrupt, text box  │ Playwright/Chromium         │ action timeline  │
└──────────────────────┴─────────────────────────────┴──────────────────┘
```

---

## Run it

```sh
cp .env.example .env            # add GROQ_API_KEY (free, no card)
uv run python phase0/probe_models.py        # pick a model from evidence
docker compose up --build       # http://127.0.0.1:8080
```

Three free providers, tried in order: **Gemini first**, then Groq, then
OpenRouter. Active primary is **`gemini-3.5-flash-lite`**.

Chosen on measured reliability, not latency. Each candidate had to call a tool
at all, emit arguments that validate, and not invent a surname nobody gave:
`gemini-3.5-flash-lite` passed 3/3 at 1.7s and batches four tool calls into one
response, while Groq's faster `qwen/qwen3.8-27b` passed **1 in 5** — Groq itself
rejects its malformed `set_field` — and is capped at **8,000 tokens a minute**,
which is five to eight turns. Full table in [`ACCEPTANCE.md`](ACCEPTANCE.md).

All three speak the OpenAI chat-completions shape, so the adapter reaches them
with a base URL and a key rather than three SDKs. Each one still needed a
provider-specific fix to the *history* it is sent, and all three bugs were
hidden by the fallback chain quietly answering from the next provider down:
Groq rejects `"tool_calls": null`, Gemini rejects a history whose tool calls
have lost their `thought_signature`, and dead model ids answer 404.

A provider enters the chain **only** once `probe_models.py` has watched its
model emit a valid tool call. Advertised tool support is metadata: four of nine
OpenRouter candidates returned prose instead, and one would have invented a
surname nobody gave. An unvalidated model is worse than none — it fails
silently, mid-demo.

For a public HTTPS URL (no account, no cost):

```sh
./run-stable.sh                 # prints the URL, supervises the tunnel,
                                # and holds off sleep
```

**Hosting is the weak point, not the model.** No free host can run Chromium in
2 GB without a payment method — checked against each vendor's own docs in
[`HOSTING.md`](HOSTING.md). So this runs on a Mac behind a tunnel.
**Tailscale Funnel** gives a stable URL free with no card and is worth the two
commands; a Cloudflare quick tunnel needs nothing but changes hostname on every
restart. Either way the Mac has to be awake.

**Funnel is live**, and verified from outside the tailnet rather than from this
machine: HTTP 200 through both public ingress IPs, a Let's Encrypt certificate
that validates, WSS carrying 8 JPEG frames over the public path, and an
independent fetch from off-network that needed no login. The hostname survives
restarts of the script, the container and the Mac. Details in
[`OPERATING.md`](OPERATING.md).

The one thing that can take it down is the Mac sleeping, which `run-stable.sh`
holds off while it runs. **Cloud Run** remains the permanent alternative and is
**not** provisioned, because it requires billing.

## Try these three things

The employer's evaluation is conversation, task completion, and interruption —
so those are what it is built for.

1. **Conversation.** *"Add a contact called Priya Raman, email
   priya@example.invalid."* Leave out the surname and it asks for it rather
   than inventing one. Ask it something mid-way — *"what fields can you
   fill?"* — and it answers, then carries on.
2. **Task completion.** Say yes when it reads the details back. It presses
   Save in the real UI, then goes back to the Contacts list and **searches for
   the record** before claiming anything.
3. **Interruption.** Correct it halfway — *"actually, make the surname
   Hartley"* — or just talk over it while it is speaking. The old plan is
   discarded, not applied late.

---

## How it is put together

One FastAPI process. One Chromium **context** per visitor. One WebSocket
carrying JSON events and JPEG frames. No database, no auth, no queue.

```
browser ──┬─ Web Speech recognition ──► transcript ─┐
          └─ speechSynthesis ◄── agent speech ──────┤ WebSocket
                                                    ▼
FastAPI   ┌─ agent.py      conversation, questions, confirmation
          ├─ workflow.py   state, epochs, confirmation tokens
          ├─ browser.py    the only module that touches Playwright
          └─ verifier      re-reads the CRM; the only thing that says "saved"
                           │
                           ▼  domain-locked to demo.us.espocrm.com
                        EspoCRM
```

**Four layers, and what each is forbidden to do:**

| Layer | May not |
|---|---|
| `agent.py` | touch the browser, or declare success |
| `workflow.py` | call the model |
| `browser.py` | decide anything — it runs a validated call and reports |
| verifier | read its answer from the save response |

### The tool vocabulary is the security boundary

Eight tools, Pydantic-validated:
`navigate_to_contacts`, `open_create_form`, `set_field`, `read_form`,
`request_confirmation`, `save_contact`, `verify_contact_saved`, `cancel_form`.

There is **no** `click(selector)`, `goto(url)` or `evaluate(js)`. Page content
is untrusted, and a vocabulary the model can aim anywhere turns a CRM record's
description field into a way to drive the browser. `set_field` accepts eight
named fields and nothing else; the model never sees raw HTML, only a
whitelisted `{field: value}` snapshot labelled as data.

### Corrections cannot be overtaken

Every utterance bumps a **turn epoch**. A tool call carrying a stale epoch is
discarded **before execution** — checked before the loop, and again between
each call of a single response, because a correction can land between two calls
the model emitted together. Speech synthesis is cancelled on the first
*interim* word of your interruption; waiting for the final transcript means
talking over the person correcting you. The in-flight model request is aborted
too.

### Saving needs a human

`save_contact` requires a token that is **minted server-side**, only after your
utterance is an actual affirmative, only when the required fields are present.
It is single-use and bound to a hash of the form, so changing a field after you
confirm kills it. The model cannot talk itself into permission. A veto word
anywhere in the sentence blocks it — *"yes, but not yet"* is not a
confirmation.

### Success means the CRM says so

`save_contact` deliberately reports only *"the CRM accepted the save"*.
`verify_contact_saved` then returns to the Contacts list, searches the surname,
and matches the record id. It does not reload the detail view, because a detail
view can render from the client-side model the save just populated — which
would be the save telling us about itself.

---

## What the live demo taught us

Everything in `phase0/` was measured against the real thing. Four findings
changed the design:

**Login has no password.** The username is a `<select>` with one option and
the submit is `#btn-login`.

**EspoCRM cannot be iframed.** `X-Frame-Options: DENY` *and*
`frame-ancestors 'self'`. Hence screenshot streaming — there was never an
iframe option.

**The inputs carry `data-name` themselves.** So
`[data-name='firstName'] input` matches **nothing** and
`input[data-name='firstName']` matches. Two probe runs went to that.

**The demo is slow and intermittently so.** `networkidle` resolves *before* the
SPA renders. So every step waits on a locator, never a duration;
`open_create_form` retries with a navigation fallback; and a timeout is
reported as a failure out loud.

Three more surfaced while building it:

**Login looked healthy and did nothing.** `domcontentloaded` fires before the
app attaches its submit handler, so the click was a no-op and every live test
failed against a page that rendered perfectly.

**The phone field accepted a value and read back empty.** EspoCRM's phone
widget keeps a bare input beside the real one; the real one carries
`.phone-number`. Caught because `set_field` reads every value back instead of
trusting `fill()`.

**EspoCRM has a duplicate check.** The save just stalled. A modal opens
— *"The record you are creating might already exist"* — with Create and Cancel.
Clicking Create automatically would be the easy fix and the wrong one, so it
comes back as a **question**, nothing is written, and you decide. It has its
own workflow stage, because showing "failed" for something awaiting an answer
would be a lie.

---

## Public-demo safeguards

| | |
|---|---|
| Isolation | one `BrowserContext` per visitor — separate cookies and storage |
| Concurrency | 3 sessions (`MAX_SESSIONS`); a fourth is told to wait, not dropped |
| Duration | 15 minutes, then the session is reaped |
| Model budget | 60 requests per session, 400 per hour globally |
| Duplicate writes | **one contact per session**, enforced server-side |
| Cleanup | contexts released on disconnect, plus a 30-second expiry sweep for the visitor whose network simply drops |
| Network | every request not to the CRM (or the Maps script it needs) is aborted and recorded |
| Credentials | server-side only; the browser never sees the key |
| Free models only | an id not on the allowlist is **refused**, and a `402` is reported rather than paid |

## Verification

```sh
uv run pytest -q                       # 45 fast tests
LIVE=1 uv run pytest -q                # + 7 against the real CRM
uv run python tests/e2e_scenarios.py <url>   # 12 acceptance checks, real model
```

| | Result |
|---|---|
| Guards (`test_guards.py`) | **20 pass** — epoch, tokens, save-once, tool validation |
| Agent loop (`test_agent_loop.py`) | **17 pass** — corrections, interrupts, refused saves, honest model failure, provider-outage-after-save, duplicate-retry, history shape |
| Resilience (`test_resilience.py`) | **8 pass** |
| Live CRM (`test_browser_live.py`) | **7 pass** — login, form round-trip, save + independent verification, verification *failing* for a record that does not exist, off-domain block, duplicate warning |
| End-to-end (`e2e_scenarios.py`) | **12/12** through the public URL with a real model |

The ones worth noticing are the negative ones: verification **failing** for a
contact that does not exist (otherwise the verifier is a rubber stamp), the
duplicate warning coming back as a question, and **every provider dying
immediately after a save** — the outcome is still verified and still spoken,
because the verifier no longer needs a model.

## Model selection

`phase0/probe_models.py` sends each free candidate a request it can only answer
by emitting a well-formed call against the real tool schema, and checks three
things: that it calls a tool at all, that the arguments validate, and that it
**does not invent a surname the user never gave**. The catalogue says 16 of 22
free models advertise `tools`; that is metadata, and this is the evidence.

## Limitations, stated plainly

- **One workflow**: creating a contact. Done properly rather than broadly.
- **Speech recognition needs Chrome, Edge or Safari.** Firefox has none, and
  recognition is server-based — audio leaves your browser. The text box does
  exactly the same thing.
- **Free tiers are the real constraint.** Gemini is primary at a documented
  250/day (it publishes no rate-limit headers, so that is not verified from the
  API); Groq allows 1,000 requests a day but only **8,000 tokens a minute**,
  which is five to eight turns; OpenRouter is 50 a day. When they run out the
  agent says exactly that rather than pretending or advising you to retry, and
  everything other than its thinking keeps working.
- **It writes to a shared public demo.** Synthetic data only, one contact per
  session, nothing destructive, no bulk action.
- **The live view sends ~0.55 frames per second** once byte-identical frames
  are dropped, rising while the page is actually changing. Not video. That
  de-duplication cut egress 78% — measured, after a first estimate that was
  five times too low.
- **Not production-hardened.** A hiring prototype: no accounts, no persistence,
  one process.
