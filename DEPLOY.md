# Cloud Run deployment plan

**Nothing here has been provisioned.** No project, no billing, no resources.
This is the plan to approve or decline.

Why Cloud Run rather than the tunnel: the tunnel URL lives only while
`run-public.sh` runs on a laptop. A recruiter opening the link at an unknown
hour needs a URL that does not depend on a machine being awake.

---

## 1. What gets deployed

The existing image, unchanged. It already listens on `$PORT`, needs no volume
and runs one worker.

```sh
gcloud run deploy crm-voice-agent \
  --source . \
  --region europe-west1 \
  --allow-unauthenticated \
  --memory 2Gi \
  --cpu 1 \
  --timeout 3600 \
  --concurrency 4 \
  --min-instances 0 \
  --max-instances 1 \
  --session-affinity \
  --set-env-vars PROVIDER_ORDER=groq,openrouter \
  --set-secrets GROQ_API_KEY=groq-key:latest,OPENROUTER_API_KEY=openrouter-key:latest
```

## 2. Why each limit is what it is

| Setting | Value | Reason |
|---|---|---|
| `--memory` | **2 GiB** | Chromium plus up to three contexts. 512 MiB is the default and is not enough; the compose file uses the same figure so a memory problem shows up locally first |
| `--cpu` | 1 | Screenshot encoding is the only sustained work |
| `--concurrency` | **4** | `MAX_SESSIONS` is 3. Above that a request would land on an instance that cannot serve it |
| `--max-instances` | **1** | **The cost ceiling.** Browser contexts live in process memory, so a second instance could not see a visitor's session anyway — and this makes runaway scaling impossible rather than unlikely |
| `--min-instances` | **0** | Scale to zero. An idle demo costs nothing; the price is a cold start |
| `--timeout` | 3600 s | A WebSocket is one long request. The 15-minute session TTL expires first |
| `--session-affinity` | on | Keeps a visitor on the instance holding their browser context |
| `--set-secrets` | Secret Manager | Keys never enter the image, the repo or an env var in the console |

## 3. Cost, and why it stays at zero

Cloud Run's perpetual free tier:

| | Free each month | This demo |
|---|---|---|
| Requests | 2,000,000 | a WebSocket is 1 request per visitor |
| Memory | 360,000 GiB-s | at 2 GiB → **50 instance-hours** |
| CPU | 180,000 vCPU-s | at 1 vCPU → **50 instance-hours** |
| Egress (North America) | 1 GiB | see below |

**The binding limit is 50 instance-hours a month.** Billing only accrues while
an instance is running, and with `min-instances 0` that is only while someone
is connected. Fifty hours is roughly **200 fifteen-minute sessions**.

**Egress is the one to watch**, and my first estimate of it was wrong by five
times — I had measured the near-empty login page rather than the CRM.

Measured properly, over the socket:

| | kB/frame | fps | kB/s | 15-min session |
|---|---|---|---|---|
| Every frame sent | 53 | 2.12 | 110 | **97 MB** |
| **Unchanged frames dropped** | 45 | 0.55 | **24** | **21 MB** |

The fix was the cause, not the number: the CRM is static while the agent is
thinking, so most frames were byte-identical. A digest comparison drops them,
with a keepalive every 3 s so a reconnecting client is not left blank. **78%
less egress**, and the live view is no less live — nothing changed in the
frames a viewer actually needed.

At 21 MB a session, 1 GiB of free egress is about **48 sessions a month**, and
beyond that the rate is roughly $0.12/GiB — so 200 sessions is about **$0.39**.

Honest summary: **a realistic recruiting demo costs $0.00–0.50 a month.** It is
not free by luck; it is free because of `max-instances 1`, `min-instances 0`
and the frame de-duplication.

## 4. Safeguards against excessive usage

Already in the application:

| | |
|---|---|
| 3 concurrent sessions | a fourth visitor is told the demo is full |
| 15-minute session TTL | plus a 30-second reaper for dropped connections |
| 60 model requests per session, 400/hour globally | |
| One contact per session | the CRM is a shared public demo |
| Free-model allowlists per provider | a `402` is reported, never paid |

To add at deploy time:

1. **A billing budget alert at $1**, with a second at $5. A budget does not cap
   spend, so it is an alarm and not a control — which is why `max-instances 1`
   is the actual control.
2. **`--max-instances 1`**, as above. This is the ceiling that makes a
   surprise bill impossible rather than unlikely.
3. **Frame cost tunable without redeploying**: `FRAME_INTERVAL_MS` (350 ms)
   and `FRAME_QUALITY` (55) are env vars. Unchanged frames are already
   dropped; raising the interval or lowering the quality cuts the rest.
4. **A removal date.** The service should be deleted once the role is decided.
   Nothing here is meant to run indefinitely.

## 5. What it requires from you

| | |
|---|---|
| A Google Cloud project with **billing enabled** | free tier charges nothing, but the card must be on file |
| `gcloud` authenticated | `gcloud auth login` |
| Two secrets created | `groq-key`, `openrouter-key` |

**Billing enablement is the decision.** Everything else is mechanical and
takes about ten minutes. I will not enable it or create any resource without
you saying so explicitly.

## 6. The alternative, for completeness

Keep the Cloudflare tunnel and run it for a scheduled window — a call, or a
day you tell the recruiter about. Zero cost, zero account, zero decision, and
the URL dies when the laptop sleeps. If the recruiter will open the link at a
time nobody controls, that is the case for Cloud Run.
