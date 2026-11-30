# Phase 0 — findings, plan, and two decisions I need

**Date:** 2026-11-30 · **Status:** reconnaissance complete, nothing implemented.

Everything below was **measured against the live demo**, not read from a
tutorial. The probes are committed (`phase0/probe_*.py`) and their raw output is
in `phase0/findings/`.

---

## 1. The good news: the whole critical path is already proven

I drove the real workflow end to end headlessly. One synthetic contact, created
and then independently verified:

```
form_ready:     true
filled_values:  {"firstName": "Avery", "lastName": "Probe180016",
                 "email": "avery.probe180016@example.invalid"}
save_seconds:   0.43
url_after_save: https://demo.us.espocrm.com/?l=en_US#Contact/view/e610328a6574942cd
record_id:      e610328a6574942cd
search_rows:    [{"id": "e610328a6574942cd",
                  "t": " Avery Probe180016 avery.probe180016@example.invalid "}]
VERIFIED:       true
```

Verification deliberately does **not** trust the save response: it returns to
the list, searches for the surname, and matches the record id. That is the
mechanism the agent will use before it says "saved".

Screenshots of every step are in `phase0/findings/01..07-*.png`.

## 2. Login is trivial — and not what the documentation implies

There is **no password**. The username field is a `<select>` with exactly one
option.

| | |
|---|---|
| Username | `select#field-userName` — one option, `admin` / "Administrator" |
| Language | `select#field-language` — default `en_US` |
| Submit | `button#btn-login` |
| Password | **none** |

My first probe tried `fill("#field-userName", "admin")` and got
`Element is not an <input>` — which is the useful kind of early failure.

## 3. EspoCRM cannot be embedded in an iframe. Confirmed, not assumed

```
x-frame-options: DENY
content-security-policy: ... frame-ancestors 'self'
                             frame-ancestors https://*.espocrm.com
```

**Both** mechanisms block it. The live view must therefore be **server-side
screenshot streaming** — there is no iframe fallback to argue about.

## 4. The locator map, and the trap in it

The inputs **carry** `data-name` themselves; the surrounding cells also use
`data-name`. So `[data-name='firstName'] input` matches **nothing**, while
`input[data-name='firstName']` matches. I lost two probe runs to that, which is
precisely why this section exists.

| Purpose | Locator |
|---|---|
| Nav to contacts | `a[href="#Contact"]` |
| Create button | `a[data-name="create"]` |
| First name | `input[data-name="firstName"]` |
| Last name | `input[data-name="lastName"]` |
| Email | `.cell[data-name="emailAddress"] input[type="email"]` |
| Phone | `.cell[data-name="phoneNumber"] input` → `nth=0` phone, `nth=1` mobile |
| Account | `.cell[data-name="accounts"] input` (autocomplete, needs a pick) |
| Street / City / State / Zip / Country | `textarea[data-name="addressStreet"]`, `input[data-name="addressCity"]`, `…State`, `…PostalCode`, `…Country` |
| Description | `textarea[data-name="description"]` |
| **Save** | `button[data-name="save"]` |
| **Cancel** | `button[data-name="cancel"]` |
| List search | `input.text-filter` |
| Saved-record route | `#Contact/view/<id>` |

## 5. The demo is slow and intermittently so — this shapes the design

`wait_until="networkidle"` **resolved before the SPA rendered the form**. One
sequence of click-create-then-wait failed three times in a row at 30 s each,
then worked via direct hash navigation moments later.

Consequences, baked in rather than discovered later:

- Every step waits on a **condition** (a specific locator), never a duration.
- `open_create_form` retries, falling back from clicking the button to
  navigating `#Contact/create` directly.
- A step that times out is reported as a **failure to the user**, out loud. It
  is never narrated as success. This is the single most important honesty
  requirement in the brief and the demo will genuinely exercise it.

## 6. The employer's reference demo is down

`the reference demo` returns **"This demo is not available right
now."** So I cannot copy observed behaviour. What the page does describe is the
intended shape: *"a deal, brings in contacts from a spreadsheet, sets up a
follow-up and opens the month's forecast"* — multi-step CRM work driven by
voice. Our scope is one workflow done properly, which fits.

## 7. Free models that advertise tool calling — and why that is not yet proof

From OpenRouter's public catalogue (no key needed):

| | |
|---|---|
| Models listed | 472 |
| Free-tier | 22 |
| Free **and** advertising `tools` | **16** |

The strongest candidates by context: `nvidia/nemotron-3.5-lightning:free`,
`google/gemma-4-31b-it:free`, `baidu/ernie-5.5-flash-preview:free`,
`particle-ai/particle-1:free`.

**This is metadata, and the brief rightly asks for validation rather than
metadata.** I cannot validate it: there is no API key on this machine, in any
`.env`, or in the environment. See Blocker 1.

## 8. Browser speech: usable, but not universal

MDN classes `SpeechRecognition` as **"Limited availability — not Baseline
because it does not work in some of the most widely-used browsers"**, and
recognition is **server-based by default** (audio leaves the browser).
`continuous` and `interimResults` are both available, which is what makes
barge-in detection possible.

Practically: **Chrome, Edge and Safari yes; Firefox no.** `speechSynthesis` for
output is far more broadly supported.

So the **text input fallback is not a nicety, it is required**, and the UI must
say plainly which browsers do voice.

---

## 9. Blockers

### Blocker 1 — there is no LLM API key *(hard)*

No OpenRouter key exists anywhere on this machine. Nothing can do inference
without one, and I cannot validate tool calling until it exists.

**What I need:** a **free** OpenRouter key from openrouter.ai (account only, no
payment method) in `.env` as `OPENROUTER_API_KEY`. Alternatives if you prefer:
Groq or Google AI Studio both have free keys and OpenAI-compatible tool
calling; the adapter will be behind an interface either way.

First thing I do once a key exists: **probe each of the 16 candidates with a
real tool-call request** and keep the ones that actually return a well-formed
call. That result decides the model, and it goes in the README.

### Blocker 2 — public hosting needs a decision *(needs your call)*

Playwright and Chromium need roughly 1–2 GB of RAM and a long-lived WebSocket.
What I checked:

| Option | Verdict |
|---|---|
| **Hugging Face Docker Spaces** | **Ruled out** — creating a Docker Space now requires a paid plan |
| Render free web service | 512 MB and it sleeps — too little for Chromium |
| Fly.io / Railway | No standing free allowance; trial credit only |
| **Google Cloud Run** | **Fits.** 2M requests and 360,000 GB-s free per month, WebSockets supported, memory configurable to 32 GiB. At 2 GiB that is ~50 free instance-hours a month |
| **Cloudflare quick tunnel** | Free, no account, instant public HTTPS + WebSockets, from the container on this machine |

**My recommendation: Cloud Run, with the tunnel as the same-day fallback.**

Cloud Run is a real public URL that survives this laptop sleeping, and the demo
sits inside the free tier by a wide margin. It does require a Google account
**with billing enabled** — free tier charges nothing, but the card has to be on
file, so under your "no paid charges without approval" rule **I will not set
that up without you saying yes.**

The Cloudflare quick tunnel needs no account and costs nothing. It gives a
public HTTPS URL in seconds. Its honest drawback: the URL lives only while my
machine and the container are up, so it suits a scheduled demo window rather
than a link the employer opens next week.

**Fastest path:** build it Docker-first so it runs identically either way, get
it working behind a tunnel immediately, and deploy to Cloud Run as soon as you
approve the account.

### Blocker 3 — no reference behaviour to match *(minor)*

The employer's demo being down means I am matching their written description
rather than their implementation.

---

## 10. The architecture, kept small

One FastAPI process. One browser context per reviewer session. One WebSocket
carrying JSON events and JPEG frames. No database, no queue, no auth, no
Kubernetes.

```
browser (React/TS/Vite)
  ├── Web Speech recognition ──► transcript ──┐
  │                                           │  WebSocket
  └── speechSynthesis ◄── agent speech ───────┤  (JSON + JPEG frames)
                                              ▼
FastAPI
  ├── Conversation       intent, questions, confirmations  (LLM, tool calling)
  ├── Workflow state     IDLE → FORM_OPEN → COLLECTING → CONFIRMING
  │                           → SAVING → VERIFYING → DONE | FAILED
  ├── Executor           the only thing that touches Playwright
  └── Verifier           re-reads the CRM; the only thing allowed to say "saved"
         │
         ▼  Playwright / Chromium, domain-locked to demo.us.espocrm.com
      EspoCRM demo
```

**The four separations that matter**

| Layer | May not |
|---|---|
| Conversation | touch the browser, or declare success |
| Workflow state | call the model |
| Executor | decide anything — it runs a validated tool call and reports |
| Verifier | read its answer from the save response |

**The constrained tool vocabulary** — seven tools, Pydantic-validated
arguments, nothing free-form:

`navigate_to_contacts` · `open_create_form` · `set_field(field, value)` ·
`read_form()` · `save_contact(confirmation_token)` · `verify_contact_saved()` ·
`cancel_form()`

`set_field` accepts only the fields in §4's table. There is no
`click(selector)` and no `evaluate(js)` — a tool vocabulary the model can aim
anywhere is the thing that makes prompt injection from page content dangerous.

**Correction and interruption safety.** Every user utterance increments a
**turn epoch**. A tool call arriving with a stale epoch is **discarded before
execution**, so a model response in flight when you correct yourself cannot
apply the old value. Speech synthesis is cancelled on barge-in, and the
in-flight LLM request is aborted.

**Duplicate submissions.** `save_contact` requires a `confirmation_token`
issued only after an explicit spoken confirmation, usable **once**, and bound
to a hash of the form contents. Changing a field after confirming invalidates
it. A second save attempt in the same session is refused, not retried.

**Untrusted page content.** The model never sees raw HTML. `read_form` returns
a whitelisted `{field: value}` snapshot, labelled as data. Navigation is locked
to `demo.us.espocrm.com`; anything else is refused and logged.

**Session isolation.** One `BrowserContext` per session — separate cookies and
storage — torn down on disconnect, with a session cap so two reviewers at once
cannot exhaust the box.

## 11. Acceptance criteria, executable

| # | Criterion | How |
|---|---|---|
| 1 | Login reaches the contact list | integration, real demo |
| 2 | The create form opens, with the retry fallback exercised | integration |
| 3 | Every mapped field sets and reads back its value | integration |
| 4 | A missing surname is asked for, not invented | conversation test |
| 5 | A correction before saving changes the field | integration |
| 6 | A stale-epoch tool call is discarded | unit |
| 7 | `save_contact` without a confirmation token is refused | unit |
| 8 | A confirmation token is single-use | unit |
| 9 | Editing a field after confirming invalidates the token | unit |
| 10 | Success is reported **only** after list-search verification | integration |
| 11 | A forced save failure reports failure and never claims success | integration, fault-injected |
| 12 | Navigation off `demo.us.espocrm.com` is refused | unit |
| 13 | Two sessions get separate contexts and see no shared state | integration |
| 14 | A chosen model returns a well-formed tool call | script, needs the key |
| 15 | `docker compose up` serves the UI and a working session | script |

## 12. Stages

| | | |
|---|---|---|
| S1 | Backend skeleton: FastAPI, WebSocket, session manager, Playwright executor, the seven tools, domain lock | ~1.5 h |
| S2 | Model probe → pick a model from evidence; conversation layer, workflow state machine, epochs, confirmation tokens | ~1.5 h |
| S3 | Frontend: transcript, live view, mic, interrupt/stop, text fallback, timeline, status | ~1.5 h |
| S4 | Verification, honest failure reporting, criteria 1–15 | ~1 h |
| S5 | Dockerfile, compose, deploy, README with the model evidence and limitations | ~1 h |

**~6.5 hours**, S2 gated on Blocker 1 and S5 on Blocker 2. S1 and S3 can start
now; neither needs a key.

## 13. What I will not build

No Kubernetes, microservices, database, user accounts, or CRM API shortcut.
Browser automation only, as specified. No second workflow until the first is
genuinely good. Synthetic contact data only; nothing destructive and no bulk
action against the shared demo.

---

## 14. The two answers I need to continue

1. **An OpenRouter key** (free, no card) — or say which provider you prefer.
2. **Deployment**: approve a Google account with billing enabled for Cloud Run's
   free tier, or choose the Cloudflare tunnel and accept the URL being
   session-bound.

S1 and S3 proceed without either. Say the word and I will start them while you
sort the key.
