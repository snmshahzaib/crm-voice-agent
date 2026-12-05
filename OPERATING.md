# Running the demo

**Live now.** One stable URL:

```
https://shahzaibs-macbook-pro.tail9a9077.ts.net
```

The name comes from this Mac plus your tailnet, so restarting the script, the
container or the machine cannot change it. Verified below from outside the
tailnet.

---

## The four commands

| | |
|---|---|
| **Start** | `./run-stable.sh` |
| **Stop** | `Ctrl-C` (sleep hold only), then `docker compose down` |
| **Restart** | `docker compose restart` — the URL does not change |
| **Monitor** | `./status.sh` |

Leave `run-stable.sh` running: it is what holds off idle sleep. **Ctrl-C does
not take the demo down** — the Funnel config lives in the Tailscale daemon and
the container is detached, so both keep serving. What you lose is the sleep
hold, after which the Mac can sleep and take the demo with it.

### If the URL returns HTTP 502

**502 means Funnel is fine and the app behind it is not.** Funnel answers from
Tailscale's edge whether or not your Mac is serving anything, so a 502 is
always the backend.

```sh
./status.sh          # names the cause outright
```

It happened once, and the cause was **the Docker daemon not running** — Docker
Desktop does not start at login by default. `restart: unless-stopped` cannot
help there, because there is no daemon left to do the restarting. Recovery:

```sh
open -a Docker        # wait ~10s for the daemon
./run-stable.sh       # brings the container up; Funnel is still published
```

`status.sh` now says `the DOCKER DAEMON is down -- this is why the public URL
returns 502` instead of just "not answering", which is what sent me looking at
the tunnel the first time.

### Keeping it up without a terminal *(recommended)*

`run-stable.sh` holds the sleep lock **in a terminal session**, so it dies when
that session does — which is the other half of why the demo went down. One
command installs a login agent instead:

```sh
./install-autostart.sh            # install and start
./install-autostart.sh --remove   # undo, completely
```

No sudo. It is a LaunchAgent in your own `~/Library/LaunchAgents`, running
[`keepalive.sh`](keepalive.sh), which every 60 seconds:

- starts Docker Desktop if the daemon is down,
- brings the container up if `/healthz` does not answer,
- republishes Funnel if it is missing,
- and holds off idle sleep for as long as it lives.

Log: `/tmp/crm-keepalive.log`. Docker Desktop's own "start at login" is also now
enabled on this Mac (`AutoStart: true`), so the daemon comes back on its own
after a reboot.

It starts the engine with **`docker desktop start`**, not `open -a Docker`.
That matters: with Docker Desktop's UI already running, `open -a Docker` only
opens the dashboard — the process shows `--reason=open-tray` — and the engine
never starts. The first version of this agent retried that for nine minutes
and got nowhere. If the engine is still down after three tries it does
`docker desktop stop` first, because a wedged UI makes `docker desktop start`
answer "Docker Desktop is already running" and do nothing.

### Longer form

```sh
# start: app + Funnel + sleep hold, prints the URL
./run-stable.sh

# stop
Ctrl-C                                  # releases the sleep hold ONLY
docker compose down                     # stop the app
tailscale funnel --off 8080             # unpublish the URL

# restart just the app, keeping the URL
docker compose restart

# monitor
./status.sh                             # app, exposure, tunnel, sleep
docker compose logs -f --tail 50        # live application log
tailscale funnel status                 # what is published
curl -s localhost:8080/healthz | python3 -m json.tool
```

`./status.sh` checks external reachability through the **public** Funnel
ingress, resolved via 8.8.8.8 — not by curling the hostname, which on this
machine MagicDNS points at the tailnet address so the request never leaves the
tailnet. That check used to pass without testing anything.

---

## Verified, 2026-12-04

| Check | Result |
|---|---|
| HTTPS certificate | **PASS** — Let's Encrypt, `CN=shahzaibs-macbook-pro.tail9a9077.ts.net`, `Verify return code: 0 (ok)` |
| Funnel published | **PASS** — `https://…ts.net (Funnel on)` → `proxy http://127.0.0.1:8080` |
| Reachable from outside the tailnet | **PASS** — HTTP 200 through **both** public ingress IPs (`103.84.155.153`, `103.84.155.217`), pinned with `--resolve`. 2.7–3.1 s via the edge against 0.048 s direct, which is how you can tell it really left the tailnet |
| No Tailscale account needed | **PASS** — fetched independently from outside this network entirely; 200 JSON, no login, no sign-in page |
| WebSocket + live screenshots over Funnel | **PASS** — WSS through ingress `103.84.155.153`, **8 JPEG frames, 111,772 bytes**; TCP peer confirmed as the public IP |
| Hostname stable across restarts | **PASS** — `docker compose restart`, then the public URL still answered 200 on the same hostname |
| Automatic process recovery | **PASS** — `pkill -9 uvicorn` inside the container: `RestartCount 0 → 1`, `StartedAt` moved, and the public URL answered 200 afterwards |
| Sleep prevention | **PASS** — `PreventUserIdleSystemSleep 1`, held by a caffeinate whose **parent is ours**. `status.sh` checks the parentage now: it had reported a pass while the real holder was an unrelated `caffeinate -i -t 300` due to expire in five minutes and our own child was dead |
| Only the app port exposed | **PASS** — Docker publishes `127.0.0.1:8080` only; **refused** on the LAN (`192.168.18.72`) and on the tailnet IP (`100.89.83.16`), checked while the app was confirmed answering on loopback so the refusals mean something |
| No internal services public | **PASS** — `/docs`, `/redoc`, `/openapi.json` now **404**. The public surface is `/`, `/healthz` and `/ws` |
| No credentials exposed | **PASS** — no key or key prefix in the served bundle, in git, or in the image; `.env` excluded by `.dockerignore`; none in live WebSocket traffic |
| Free | **PASS** — OpenRouter spend **$0**; Gemini and Groq free tiers, no card; no billing anywhere |

`docker kill` deliberately does **not** restart the container: `unless-stopped`
treats an explicit kill as intentional. A crash of the app process does, which
is the case that matters.

## Still open

The **voice checklist** (`VOICE-CHECKLIST.md`) — microphone, audible speech and
barge-in. I cannot grant a microphone permission or speak into one, so those
checks are yours, and acceptance is not complete until they pass.
