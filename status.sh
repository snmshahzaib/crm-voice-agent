#!/usr/bin/env bash
# One screen: is the demo up, reachable, and on free providers?
set -uo pipefail
cd "$(dirname "$0")"
PORT=8080

ok()   { printf '  \033[32m✓\033[0m %s\n' "$*"; }
bad()  { printf '  \033[31m✗\033[0m %s\n' "$*"; }
info() { printf '    %s\n' "$*"; }

printf '\n== app ==\n'
if curl -fsS -m 5 "http://127.0.0.1:${PORT}/healthz" >/dev/null 2>&1; then
  ok "answering on 127.0.0.1:${PORT}"
  curl -s "http://127.0.0.1:${PORT}/healthz" | python3 -c '
import json, sys
d = json.load(sys.stdin)
q = d.get("quota") or {}
print("    providers :", d["providers"])
print("    primary   :", d["model"])
print("    sessions  :", str(d["sessions_active"]) + "/" + str(d["sessions_max"]))
if q.get("limit"):
    print("    openrouter:", str(q.get("remaining")) + "/" + str(q.get("limit")),
          "free requests, spend $" + str(q.get("spend_usd")))
'
else
  bad "not answering on 127.0.0.1:${PORT}"
  info "docker compose up -d"
fi

RESTARTS="$(docker inspect crm-voice-agent-app-1 --format '{{.RestartCount}}' 2>/dev/null)"
[ -n "$RESTARTS" ] && info "container restarts since creation: $RESTARTS"

printf '\n== exposure ==\n'
LAN="$(ipconfig getifaddr en0 2>/dev/null || ipconfig getifaddr en1 2>/dev/null)"
if [ -n "$LAN" ]; then
  if curl -fsS -m 3 "http://${LAN}:${PORT}/healthz" >/dev/null 2>&1; then
    bad "reachable on the LAN at ${LAN}:${PORT} — it should not be"
  else
    ok "not reachable on the LAN (${LAN}) — loopback only"
  fi
fi

printf '\n== tunnel ==\n'
if command -v tailscale >/dev/null && tailscale status >/dev/null 2>&1; then
  HOST="$(tailscale status --json | python3 -c '
import json, sys
print((json.load(sys.stdin).get("Self") or {}).get("DNSName", "").rstrip("."))
')"
  info "tailnet name: ${HOST:-unknown}"
  if tailscale funnel status 2>/dev/null | grep -q "https://"; then
    ok "Funnel is published"
    tailscale funnel status 2>/dev/null | sed 's/^/    /' | head -6
    if curl -fsS -m 10 "https://${HOST}/healthz" >/dev/null 2>&1; then
      ok "reachable from outside at https://${HOST}"
    else
      bad "https://${HOST} did not answer (DNS can take 10 min the first time)"
    fi
  else
    bad "Funnel is not published"
    info "./run-stable.sh  (it prints the enable link if the tailnet needs it)"
  fi
else
  bad "tailscale is not running"
  info "sudo brew services start tailscale && tailscale up"
fi

printf '\n== sleep ==\n'
if pmset -g assertions 2>/dev/null | grep -q 'PreventUserIdleSystemSleep.*1'; then
  ok "idle sleep is held off"
else
  bad "idle sleep is NOT held off — the demo will go unreachable"
  info "./run-stable.sh holds it while running"
fi
printf '\n'
