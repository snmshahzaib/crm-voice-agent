# Zero-cost hosting: what I checked, and what to do

**Conclusion first: no free host meets the bar.** Every platform that can run
Chromium in 2 GB now requires a payment method. Checked against each vendor's
own documentation on **2026-12-01**, not against free-tier blog posts.

So the demo runs on your Mac behind a tunnel. **Tailscale Funnel** gives a
stable URL for free with no card; it needs two commands from you, below.

---

## 1. What was ruled out, and by whose words

| Platform | Verdict | The reason, from their docs |
|---|---|---|
| **Hugging Face Docker Spaces** | **Out** | *"Gradio and Docker Spaces run on compute and require a paid plan to create: PRO for personal accounts."* The free CPU tier is 2 vCPU / 16 GB — which would have been ample — but a free personal account cannot create a Docker Space at all |
| **Render** free web service | **Out** | *"0.1 CPU / 512 MB RAM"*, and *"spin down after 15 minutes without receiving any inbound traffic"* with a ~1 minute cold start. 512 MB cannot hold Chromium |
| **Northflank** Free | **Out** | Always-on and $20/month of resources, which would fit — but *"a valid payment method is required to help prevent abuse"* |
| **Koyeb** | **Out** | Card required since February 2026, with a $29 pre-authorisation hold. Free tier is 0.1 vCPU / 512 MB anyway |
| **Fly.io** | **Out** | No free allowance for new accounts since 2024; a $5/month Free plan was announced 2026-11-23, which needs a card and would not cover a 2 GB always-on machine |
| **Google Cloud Run** | **Excluded by your decision** | Technically the best fit and free in practice, but billing must be enabled |
| **Oracle Cloud Always Free** | **Out on your criteria** | The one platform that genuinely fits — 24 GB ARM, always free, never expires — but a card is required for identity verification. Flagged because if you ever relax "no card", this is the answer rather than Cloud Run |
| Vercel / Netlify / Cloudflare Workers | **Out** | Serverless. No long-running process, no Chromium, no persistent WebSocket. Cloudflare Containers needs a paid plan |
| GitHub Codespaces | **Out** | 60–120 free core-hours a month, but it stops after 30 minutes idle and the forwarded URL dies with it. Not a URL a recruiter can open unannounced |

**The pattern is not an accident.** Free tiers large enough to run a browser
became a crypto-mining target, so the survivors all gate on a card. The ones
that still do not — Render, Koyeb — shrank to 512 MB, which is the one thing
Chromium cannot work with.

## 2. What to do instead

### Tailscale Funnel — stable URL, free, no card *(recommended)*

Funnel is *"available for all plans"*, needs no card, and gives a **persistent**
HTTPS URL of the form `https://<machine>.<tailnet>.ts.net`. That is the
important difference from a Cloudflare quick tunnel, whose hostname is random
and changes every single restart — so a link you have already sent stops
working.

**Two commands, both needing you** (one wants `sudo`, the other a browser
login, so I could not run them):

```sh
sudo brew services start tailscale     # runs tailscaled, and at every boot
tailscale up                           # opens a browser to authenticate
```

Then:

```sh
./run-stable.sh
```

It detects Tailscale, enables Funnel on port 8080, prints the stable URL and
writes it to `.public-url`.

If `tailscale funnel` refuses, the tailnet needs **HTTPS certificates** and
**Funnel** switched on once in the admin console (`DNS` → *Enable HTTPS*, and
the Funnel node attribute). The command says so when that is the problem.

Funnel's own limits, from its documentation: ports **443, 8443 and 10000**
only — we use 443 — and *"traffic sent over a Funnel is subject to
non-configurable bandwidth limits"*. At our measured **21 MB per 15-minute
session** that is unlikely to bite, but it is not a published number, so I
cannot promise it.

### Cloudflare quick tunnel — zero setup, unstable URL *(the fallback)*

Already working, nothing to install, no account. `run-stable.sh` uses it
automatically when Tailscale is not up, and **supervises** it: if the tunnel
drops it is restarted and the new URL printed, because it will be a different
one.

---

## 3. The limitations, stated plainly

Both options run on your Mac. That has consequences worth being honest about
rather than discovering during a recruiter's visit.

| | |
|---|---|
| **The Mac must be awake and online.** | `run-stable.sh` holds off idle sleep with `caffeinate -i -m`. It cannot stop a **lid close on battery**, and nothing can. Leave it plugged in with the lid open, or set *Prevent automatic sleeping* in Energy Saver |
| **Closed laptop ⇒ dead demo.** | This is the real cost of zero-cost hosting, and it is not fixable without either a card or a machine that stays on |
| **Home internet is the uplink.** | A router reboot or ISP blip takes the demo down. Tailscale reconnects on its own; the quick tunnel gets restarted by the script |
| **One Mac, three sessions.** | `MAX_SESSIONS=3`, each a Chromium context. Fine for one reviewer, not for a link shared widely |
| **Quick-tunnel URLs are disposable.** | Every restart is a new hostname. Do not send one to a recruiter — use Funnel for that |
| **Tailscale bandwidth is unpublished.** | *"non-configurable bandwidth limits"*. Our 21 MB a session should be far inside it; I cannot prove it |

### The honest recommendation

For **a scheduled call** — you are at the machine anyway — either tunnel is
fine, and the Cloudflare one needs nothing.

For **a link in an application that someone opens whenever they get to it**,
neither is reliable, because your Mac will be closed at some point. The only
fixes are a card (Cloud Run inside its free tier, or Oracle Always Free) or a
machine that stays on. **If the link must work unattended, say so and I will
set up Cloud Run the moment you approve billing** — the image is already
compatible and `DEPLOY.md` has the plan, priced at $0.00–0.50 a month.

A middle path that costs nothing: send the Funnel URL **and** a line saying
the demo is live on request, with a recorded walkthrough attached. The
recruiter can watch immediately and try it live when you are around.

---

## 4. Model providers: unchanged and already validated

Not re-run — the key arrived last session and the validation is recorded in
`ACCEPTANCE.md`.

| | |
|---|---|
| **Primary** | `groq/qwen/qwen3.8-27b` — 0.4 s, no card, but **8,000 tokens/min** = 5–8 turns/min |
| **Fallback** | `openrouter/baidu/ernie-5.5-flash-preview:free` — 50/day, **$0** spent |
| Validated | 12/12 scenario checks on Groq, twice, through the public URL |
| Failover | tested against a real failure, not a simulated one |

Groq's request allowance is generous, but its **8,000 tokens a minute** is
not: that is 5–8 agent turns before a 429, measured from its own
`x-ratelimit` headers. So the model side is not as solid as this document
previously claimed — the fallback chain carries real load. **Hosting is still
the weaker of the two.**
