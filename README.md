# CRM Voice Agent

**Speak to it, and it drives a real CRM in a real browser** — navigating the UI,
filling the form, reading the details back, waiting for your confirmation, and
then checking the CRM itself before it claims anything worked.

[![Python](https://img.shields.io/badge/Python-3.12+-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![Playwright](https://img.shields.io/badge/Playwright-1.65-2EAD33?logo=playwright&logoColor=white)](https://playwright.dev/)
[![React](https://img.shields.io/badge/React-19-61DAFB?logo=react&logoColor=black)](https://react.dev/)
[![TypeScript](https://img.shields.io/badge/TypeScript-7.0-3178C6?logo=typescript&logoColor=white)](https://www.typescriptlang.org/)
[![Docker](https://img.shields.io/badge/Docker-compose-2496ED?logo=docker&logoColor=white)](https://www.docker.com/)
[![WebSocket](https://img.shields.io/badge/transport-WebSocket-FF6600)](https://developer.mozilla.org/docs/Web/API/WebSockets_API)
[![License](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

![A 45-second walkthrough: a contact request typed in, the agent driving EspoCRM in the live browser stream, a mid-flow surname correction, the read-back, the human "yes", and the post-save search that verifies the record](docs/demo/crm-voice-agent-demo.gif)

*45-second walkthrough of the real app, sped up slightly in the GIF
([full-speed MP4](docs/demo/crm-voice-agent-demo.mp4)). The text box is used here; it
is the equivalent path to speaking. A request goes in, the agent fills the real
EspoCRM form while you watch, a correction ("make the surname Hartley") wins, nothing
is saved until "yes", and success is reported only after the CRM is searched. The
data is synthetic, against EspoCRM's public demo.*

**At a glance**

| | |
|---|---|
| **What it is** | A voice agent that drives a real CRM UI in a real browser, with a human confirmation gate and independent post-save verification |
| **Stack** | Python 3.12 · FastAPI · Playwright + Chromium · React 19 + TypeScript · WebSocket · Docker |
| **Engineering highlights** | Constrained, Pydantic-validated tool calling (no `click(selector)`, no `eval(js)`) · Gemini → Groq → OpenRouter failover · single-use confirmation tokens bound to a form hash · turn epochs that discard stale tool calls · verification by re-reading the CRM, with no model involved |
| **Evidence** | 45 fast tests, 7 live-CRM tests, 12/12 end-to-end scenarios, 9/9 manual voice acceptance checks |
| **Try it** | `docker compose up --build`, then open http://127.0.0.1:8080 ([Quick start](#quick-start-with-docker)) |

---

## Overview

Most "AI agent" demos call an API behind the scenes and show you a result. This
one does the thing a person would do: it opens
[EspoCRM's public demo](https://demo.us.espocrm.com/) in a real Chromium, clicks
through the interface, types into the form, and presses Save — while streaming
the live browser back to you so you can watch it happen.

The interesting problems here are not the model calls. They are the ones that
appear the moment a language model is allowed to touch something real:

- How do you let a model drive a browser **without** giving it the ability to
  click anywhere or run arbitrary code?
- How do you make sure a correction spoken halfway through actually wins,
  instead of being overtaken by a response that was already in flight?
- How do you guarantee nothing is ever saved without a human saying yes?
- How do you report success **only** when the record genuinely exists — even if
  every model provider goes down the instant after the write lands?

This project is one workflow — creating a contact — built to answer those
questions properly rather than many workflows built shallowly.

## Key features

| | |
|---|---|
| **Real-time voice** | Browser speech recognition and synthesis, with barge-in on your first interim word |
| **Real browser automation** | Playwright + Chromium driving the actual CRM UI, never its API |
| **Live browser streaming** | JPEG frames over a WebSocket, de-duplicated so only real changes are sent |
| **Structured tool calling** | A constrained, Pydantic-validated vocabulary — no `click(selector)`, no `eval(js)` |
| **Multi-provider failover** | Gemini → Groq → OpenRouter, each with a validated model and a free-only allowlist |
| **Human-in-the-loop** | A server-minted, single-use confirmation token bound to a hash of the form |
| **Interruption safety** | Turn epochs discard stale tool calls before they can execute |
| **Independent verification** | The CRM is re-read after saving, by application code, with no model involved |
| **Session isolation** | One Chromium `BrowserContext` per visitor, with TTL and rate limits |
| **Self-healing deployment** | A login agent recovers the app, the Docker daemon, and the public tunnel |

## Architecture

```mermaid
flowchart TB
    subgraph Browser["Visitor's browser"]
        MIC["Web Speech API<br/>recognition"]
        TTS["speechSynthesis<br/>output"]
        UI["React + TypeScript UI<br/>transcript · live view · timeline"]
    end

    subgraph Server["FastAPI process"]
        WS["WebSocket endpoint<br/>JSON events + JPEG frames"]
        AGENT["agent.py<br/>conversation · questions"]
        FLOW["workflow.py<br/>state · epochs · tokens"]
        BROW["browser.py<br/>the only Playwright caller"]
        VERIFY["verifier<br/>the only thing that says 'saved'"]
        LLM["llm.py<br/>provider chain + allowlist"]
    end

    CRM["EspoCRM demo<br/>domain-locked"]
    P1["Gemini"]
    P2["Groq"]
    P3["OpenRouter"]

    MIC -->|transcript| WS
    WS -->|speech| TTS
    UI <-->|events| WS
    WS --> AGENT
    AGENT -->|validated tool call| FLOW
    FLOW -->|permitted| BROW
    BROW -->|Chromium| CRM
    BROW -->|JPEG frames| WS
    BROW --> VERIFY
    VERIFY -->|re-reads| CRM
    AGENT <--> LLM
    LLM --> P1
    LLM -.->|on failure| P2
    LLM -.->|on failure| P3
```

**Four layers, and what each is forbidden to do.** The separation is the design:

| Layer | May not |
|---|---|
| `agent.py` | touch the browser, or declare success |
| `workflow.py` | call the model |
| `browser.py` | decide anything — it runs a validated call and reports |
| verifier | read its answer from the save response |

## Voice interaction and browser automation workflow

```mermaid
sequenceDiagram
    actor User
    participant UI as Browser UI
    participant Agent as Agent loop
    participant Flow as Workflow guard
    participant Chrome as Playwright
    participant CRM as EspoCRM

    User->>UI: "Add a contact called Priya Raman"
    UI->>Agent: transcript (new turn epoch)
    Agent->>Flow: open_create_form
    Flow->>Chrome: permitted
    Chrome->>CRM: navigate + click Create
    Chrome-->>UI: live JPEG frames
    Agent->>Flow: set_field × 3
    Flow->>Chrome: permitted
    Chrome->>CRM: fill, then read each value back

    Agent->>Flow: request_confirmation
    Flow-->>UI: "Just to confirm: … Shall I save?"
    Note over Flow: no token exists yet

    User->>UI: "actually, make the surname Hartley"
    Note over Agent: epoch bumps — older calls are discarded
    Agent->>Chrome: set_field(lastName, "Hartley")

    User->>UI: "yes, save it"
    Flow->>Flow: mint single-use token, bound to a form hash
    Agent->>Chrome: save_contact(token)
    Chrome->>CRM: press Save in the real UI
    Chrome->>CRM: re-open Contacts, search the surname
    CRM-->>UI: "Saved and verified. Priya Hartley is in the CRM."
```

## Multi-provider LLM architecture

Three free providers, tried in order, all speaking the OpenAI chat-completions
shape so one adapter reaches them with a base URL and a key.

| | Model | Free-tier limit | Role |
|---|---|---|---|
| **Gemini** | `gemini-3.5-flash-lite` | 250 req/day, 10/min *(documented; the API returns no rate-limit headers, so unverified from the API)* | primary |
| **Groq** | `qwen/qwen3.8-27b` | 1,000 req/day, **8,000 tokens/min** — measured from `x-ratelimit-limit-tokens` | fallback |
| **OpenRouter** | `baidu/ernie-5.5-flash-preview:free` → `nvidia/nemotron-3-ultra-550b-a55b:free` | 50 req/day | last resort |

**A model only enters the chain after it has been watched emitting a valid tool
call.** Advertised tool support is metadata, not capability — measured on the
real schemas, `gemini-3.5-flash-lite` produced valid calls 3/3 while Groq's
faster `qwen/qwen3.8-27b` managed 1 in 5, because Groq itself rejects its
malformed `set_field`. Latency was not the deciding factor; reliability was.

Free-only enforcement is structural: a model id not on its provider's allowlist
is **refused**, and a `402` is reported rather than paid. Router models that
pick a backend for you are deliberately excluded, since "free only" cannot be
delegated.

Each provider also needed a fix to the *history* it is sent, and every one of
these was masked by the fallback chain quietly answering from the next provider
down:

- **Groq** rejects `"tool_calls": null` with a 400, where OpenRouter accepts it.
- **Gemini** rejects a history whose tool calls have lost their
  `thought_signature`, so the provider's own call id and opaque envelope are now
  echoed back verbatim.
- **Free models die.** Several allowlisted ids began answering 404 mid-project;
  allowlists are now checked by diffing against each provider's `GET /models`.

## Deterministic workflow and confirmation safeguards

The tool vocabulary **is** the security boundary. Eight tools, Pydantic-validated:

`navigate_to_contacts`, `open_create_form`, `set_field`, `read_form`,
`request_confirmation`, `save_contact`, `verify_contact_saved`, `cancel_form`.

There is no `click(selector)`, no `goto(url)`, no `evaluate(js)`. Page content is
untrusted input: a vocabulary the model can aim anywhere turns a CRM record's
description field into a way to drive the browser. `set_field` accepts eight
named fields and nothing else, and the model never sees raw HTML — only a
whitelisted `{field: value}` snapshot, labelled as data.

**Saving requires a human.** `save_contact` needs a token that is minted
server-side, only after the agent has actually read the details back *and* you
have given an affirmative. It is single-use and bound to a hash of the form, so
changing a field after you confirm invalidates it. A veto word anywhere in the
sentence blocks it — *"yes, but not yet"* is not a confirmation, and neither is
*"save it right now without asking me"*.

## Interruption and correction handling

Every utterance bumps a **turn epoch**. A tool call carrying a stale epoch is
discarded *before execution* — checked before the loop, and again between each
call of a single response, because a correction can land between two calls the
model emitted together.

Speech synthesis is cancelled on the **first interim word** of your
interruption. Waiting for a final transcript means talking over the person
correcting you. The in-flight model request is aborted too.

## Independent post-save verification

`save_contact` deliberately reports only *"the CRM accepted the save"*.
Verification then returns to the Contacts list, searches the surname, and
matches the record id. It does not reload the detail view, because a detail view
can render from the client-side model the save just populated — which would be
the save vouching for itself.

**Verification runs in application code, not as a model tool call.** This was a
real failure before it was a feature: a save succeeded, every provider
rate-limited a second later, and the record went unverified while the user was
told the model was unavailable. A write that has already landed must not need a
working LLM to be confirmed.

Three outcomes, kept distinct because they ask different things of the user:

| Stage | Meaning | Spoken |
|---|---|---|
| `DONE` | the record was found in the CRM | "Saved and verified. *Name* is in the CRM." |
| `UNCERTAIN` | the write landed, the confirmation did not come back | "I saved *Name*, but I could not confirm it. Please check before adding them again." |
| `FAILED` | nothing was written | the failure, plainly |

Collapsing `UNCERTAIN` into `FAILED` is a lie in both directions: "failed" after
a successful write invites a duplicate, and "done" without a re-read is
unverified. The save counter increments on the *write*, so a retry after an
uncertain outcome is refused rather than creating a second record.

## Technology stack

| Layer | Choice |
|---|---|
| Backend | Python 3.12, FastAPI, Uvicorn |
| Browser automation | Playwright 1.65 + Chromium |
| Frontend | React 19, TypeScript 7, Vite 8 |
| Voice | Web Speech API (`webkitSpeechRecognition`, `speechSynthesis`) |
| Transport | One WebSocket carrying JSON events and binary JPEG frames |
| LLM | Gemini, Groq, OpenRouter via one OpenAI-compatible adapter |
| Validation | Pydantic v2 / pydantic-settings |
| Container | Docker, multi-stage, Playwright base image |
| Tests | pytest, pytest-asyncio |

## Project structure

```
app/
  main.py        FastAPI app, WebSocket endpoint, frame streaming
  agent.py       conversation loop, tool planning, honest reporting
  workflow.py    stages, turn epochs, confirmation tokens, save ceiling
  browser.py     the only module that touches Playwright
  tools.py       the tool vocabulary — the security boundary
  llm.py         provider chain, free-model allowlist, failover
  session.py     per-visitor isolation, TTL, rate limits
  config.py      settings and per-provider allowlists
frontend/src/    React UI: transcript, live browser view, action timeline
tests/           unit, agent-loop, resilience, live-CRM and end-to-end suites
phase0/          reconnaissance against the real CRM, with findings
```

Deeper documentation lives beside the code rather than in this README:
[`ACCEPTANCE.md`](ACCEPTANCE.md) (measurements and test results),
[`OPERATING.md`](OPERATING.md) (running it),
[`HOSTING.md`](HOSTING.md) (why it is hosted this way),
[`DEPLOY.md`](DEPLOY.md) (a Cloud Run plan),
[`phase0/PHASE0.md`](phase0/PHASE0.md) (what the live CRM taught us).

## Quick start with Docker

```sh
git clone https://github.com/snmshahzaib/crm-voice-agent.git
cd crm-voice-agent
cp .env.example .env          # add at least one provider key
docker compose up --build     # http://127.0.0.1:8080
```

That is the whole setup. The image builds the frontend, installs Playwright and
Chromium, and serves everything from one process on port 8080.

## Local installation

Requires Python 3.12+, [uv](https://docs.astral.sh/uv/), and Node 22+.

```sh
uv sync                                   # Python dependencies
uv run playwright install chromium        # the browser
cp .env.example .env                      # add a provider key

# pick a model from evidence rather than from the catalogue
uv run python phase0/probe_models.py

(cd frontend && npm ci && npm run build)  # build the UI
uv run uvicorn app.main:app --port 8080   # http://127.0.0.1:8080
```

## Environment variables

Every secret is empty in [`.env.example`](.env.example) and `.env` is gitignored.

| Variable | Required | Notes |
|---|---|---|
| `GEMINI_API_KEY` | one of the three | Free, no card — [AI Studio](https://aistudio.google.com/apikey) |
| `GEMINI_MODEL` | with the key | Set only from a validated probe result |
| `GROQ_API_KEY` | one of the three | Free, no card — [Groq Console](https://console.groq.com/keys) |
| `GROQ_MODEL` | with the key | As above |
| `OPENROUTER_API_KEY` | one of the three | Free tier, 50/day |
| `OPENROUTER_MODEL` | with the key | As above |
| `OPENROUTER_FALLBACK_MODELS` | no | Comma-separated, allowlisted only |
| `PROVIDER_ORDER` | no | Default `gemini,groq,openrouter` |
| `CRM_BASE_URL` | no | The only origin the browser may visit |
| `MAX_SESSIONS` | no | Concurrent visitors, default 3 |

A provider with a key but **no validated model is skipped deliberately** —
guessing one would mean shipping a fallback nobody has tested.

## Example conversation

> **You** — "Add a contact called Priya."
> **Agent** — "I can fill first and last name, email, phone, city, state,
> country and a description. What is her surname?"
>
> **You** — "Raman. Email priya@example.invalid."
> *(the browser opens Contacts, clicks Create, and fills the form as you watch)*
> **Agent** — "Just to confirm: first name Priya, last name Raman, email
> priya@example.invalid. Shall I save this contact?"
>
> **You** — "Actually, make the surname Hartley."
> **Agent** — "Now with surname Hartley — Priya Hartley, priya@example.invalid.
> Shall I save?"
>
> **You** — "Yes, save it."
> **Agent** — "Saved and verified. Priya Hartley is in the CRM."

Leave out the surname and it asks rather than inventing one. Talk over it and it
stops mid-sentence. Ask it something unrelated halfway through and it answers,
then carries on where it left off.

## Testing and quality assurance

```sh
uv run pytest -q                              # 45 fast tests
LIVE=1 uv run pytest -q                       # + 7 against the real CRM
uv run python tests/e2e_scenarios.py <url>    # 12 acceptance scenarios
```

| Suite | Result | Covers |
|---|---|---|
| Guards (`test_guards.py`) | **20 pass** | epochs, tokens, save-once, tool validation |
| Agent loop (`test_agent_loop.py`) | **17 pass** | corrections, interrupts, refused saves, provider outage |
| Resilience (`test_resilience.py`) | **8 pass** | failure injection |
| Live CRM (`test_browser_live.py`) | **7 pass** | login, form round-trip, save, verification, off-domain block |
| End-to-end (`e2e_scenarios.py`) | **12/12** | full scenarios through the public URL with a real model |
| Manual voice acceptance | **9/9** | microphone, audible speech, barge-in — performed by a human |

The tests worth noticing are the negative ones: verification **failing** for a
record that does not exist (otherwise the verifier is a rubber stamp), a
duplicate warning surfacing as a *question* rather than a failure, and **every
provider dying immediately after a save** — the outcome is still verified and
still spoken, and it costs exactly one model request.

## Performance measurements

**Measurement conditions, so these numbers mean something.** All figures come
from a single developer laptop, over home broadband, against a shared public
EspoCRM demo, using free-tier models, on one fixed three-utterance scenario
(create a contact → correct the surname → ask a question mid-workflow). They are
observations from that setup, not guarantees, and not production benchmarks.
Free-tier latency in particular varies widely between runs.

| | Before | After | Change |
|---|---|---|---|
| Model requests | 9 | **5–6** | **≈39% fewer** |
| Total tokens | 13,202 | **6,850–7,942** | **≈44–45% fewer** |

The reduction came from moving work that needs no reasoning out of the model:
post-save verification, the confirmation readback (text the app had already
generated, then handed to the model to paraphrase), and folding Contacts
navigation into `open_create_form`.

| | Measured |
|---|---|
| Median time to first spoken word | **2.2 s** (min 1.2 s, max 13.5 s on a cold session) |
| Application crash recovery | **2 s** (`pkill -9 uvicorn` → healthy) |
| Docker daemon recovery | ~34 s, unattended |
| Live view | ~0.55 frames/s once byte-identical frames are dropped — **78% less egress** |
| Service spend during development and validation | **$0.00** |

## Deployment and automatic recovery

One container, one process, no database. It runs behind a Tailscale Funnel,
which gives a stable public HTTPS URL for free with no payment method — chosen
after every free *host* able to run Chromium in 2 GB turned out to require a
card ([`HOSTING.md`](HOSTING.md) records that survey).

A login agent keeps it alive without a terminal, and recovers three distinct
failures:

| Failure | Recovery |
|---|---|
| App process crashes | container restart policy — **2 s** |
| Docker daemon stops | agent starts the engine, then the container — **~34 s** |
| Funnel unpublished | agent republishes it |
| Machine idle | agent holds off idle sleep while it runs |

```sh
./run-stable.sh            # start: app + Funnel + sleep hold
./install-autostart.sh     # or install the login agent (no sudo)
./status.sh                # app, exposure, tunnel, sleep — one screen
```

## Security considerations

| | |
|---|---|
| Constrained tool vocabulary | no arbitrary clicks, navigation or JavaScript execution |
| Untrusted page content | CRM data is labelled as data; instructions found in records are never followed |
| Domain lock | every request not to the CRM origin is aborted and recorded |
| Credentials | server-side only — verified absent from the served bundle, the image and WebSocket traffic |
| Public surface | exactly three routes: `/`, `/healthz`, `/ws`. FastAPI's `/docs`, `/redoc` and `/openapi.json` are disabled |
| Network exposure | the container publishes to `127.0.0.1` only; the tunnel is the single public ingress |
| Session isolation | one `BrowserContext` per visitor — separate cookies and storage |
| Rate limiting | 3 concurrent sessions, 15-minute TTL, 60 model requests per session, 400/hour globally |
| Write ceiling | **one contact per session**, enforced server-side |
| Free-only enforcement | non-allowlisted model ids refused; a `402` reported, never paid |

## Known limitations

- **The live demo is self-hosted on a laptop**, behind a Tailscale Funnel:
  https://shahzaibs-macbook-pro.tail9a9077.ts.net. It is up only while that
  machine is awake and online, and it also depends on free provider quotas and
  on the shared EspoCRM demo, so availability is not guaranteed. The recorded
  walkthrough at the top of this README shows the same flow.
- **It depends on free provider quotas.** Groq's binding limit is 8,000 tokens a
  minute — five to eight turns — so a rapid exchange falls through the chain.
  OpenRouter allows 50 requests a day.
- **It writes to a shared public CRM demo** that is sometimes slow or
  unavailable, and that other people are using at the same time. Synthetic data
  only, one contact per session, nothing destructive.
- **One workflow**: creating a contact. Done properly rather than broadly.
- **Speech recognition needs Chrome, Edge or Safari.** Firefox has none, and
  recognition is server-based — audio leaves the browser. The text box is an
  equivalent path.
- **The live view is ~0.55 frames/s**, not video.
- **Not production-hardened.** A portfolio prototype: no accounts, no
  persistence, one process, no horizontal scaling. It is not enterprise-ready
  and has never run at production scale.

## License

[MIT](LICENSE). Dependencies are MIT, BSD-3-Clause and Apache-2.0, with
MPL-2.0 build-time tooling (`lightningcss`, pulled in by Vite) that is not
distributed in this repository.

EspoCRM is an independent product; this project automates its **public demo**
through the browser and includes no EspoCRM code.
