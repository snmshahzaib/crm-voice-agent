# Running the demo

One stable URL, once Funnel is switched on:

```
https://shahzaibs-macbook-pro.tail9a9077.ts.net
```

It is a property of this Mac plus your tailnet, so restarting the script, the
container or the machine cannot change it.

---

## One click still needed

Tailscale is authenticated, but Funnel is not yet enabled for the tailnet. It
said so itself, with a link for this exact machine:

```
Funnel is not enabled on your tailnet.
To enable, visit:
    https://login.tailscale.com/admin/settings/features
```

Free, no card. Click it, then `./run-stable.sh`. First-time DNS propagation can
take up to ten minutes.

`run-stable.sh` **will not** hand back a random Cloudflare URL instead — that
now has to be asked for by name (`--allow-quick-tunnel`) and is labelled
local-testing-only.

## The four commands

| | |
|---|---|
| **Start** | `./run-stable.sh` |
| **Stop** | `Ctrl-C` in that terminal, then `docker compose down` |
| **Restart** | `docker compose restart` (the URL does not change) |
| **Monitor** | `./status.sh` |

Leave `run-stable.sh` running — it holds the sleep lock. Closing the terminal
releases it.

### Longer form

```sh
# start
./run-stable.sh                      # app + Funnel + sleep hold; prints the URL

# stop
Ctrl-C                               # tunnel down, sleep hold released
docker compose down                  # stop the app too

# restart just the app, keeping the URL and the tunnel
docker compose restart

# monitor
./status.sh                          # one screen: app, tunnel, providers, sleep
docker compose logs -f --tail 50     # live application log
tailscale funnel status              # what is published
curl -s localhost:8080/healthz | python3 -m json.tool
```

## Verified

| Check | Result |
|---|---|
| Only the app port is exposed | **PASS** — Docker publishes `127.0.0.1:8080` only. Reachable on loopback; **refused** on the LAN (`192.168.18.22`) and on the tailnet IP (`100.89.83.16`) |
| Automatic process recovery | **PASS** — killed uvicorn inside the container: `RestartCount 0 → 1`, `StartedAt` changed, and the gap was shorter than one second of polling |
| Sleep prevention | **PASS** — `pmset -g assertions` shows `PreventUserIdleSystemSleep 1` held by caffeinate while the script runs, and `0` when it is not |
| Hostname stability | **PASS by construction** — the name comes from the machine and tailnet, and survived the container restart above |
| Groq primary, OpenRouter fallback | **PASS** — `providers: ['groq', 'openrouter']`, primary `qwen/qwen3.8-27b` |
| No paid services | **PASS** — OpenRouter spend **$0**, 19 of 50 free requests left; Groq free tier, no card; no billing enabled anywhere |
| Public HTTPS URL reachable externally | **NOT YET** — needs the Funnel click above |
| WebSocket + screenshot streaming over Funnel | **NOT YET** — same |

`docker kill` deliberately does **not** trigger a restart: `unless-stopped`
treats an explicit kill as intentional. A crash of the app process does
restart, which is the case that matters.

## Still open

The **voice checklist** (`VOICE-CHECKLIST.md`) — microphone, speech output and
barge-in. I cannot grant a microphone permission or speak into one, so those
five checks are yours, and acceptance is not complete until they pass.
