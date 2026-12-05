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
  # Name the actual cause. A live Funnel in front of a dead backend returns
  # HTTP 502, and the first time that happened the reason was the DOCKER
  # DAEMON being down -- which `restart: unless-stopped` cannot fix, because
  # there is no daemon to do the restarting. "not answering" alone sent me
  # looking at the tunnel.
  if ! docker info >/dev/null 2>&1; then
    bad "the DOCKER DAEMON is down -- this is why the public URL returns 502"
    info "open -a Docker     # then: docker compose up -d"
  else
    info "daemon is up, so this is the container: docker compose up -d"
    info "docker compose logs --tail 40"
  fi
fi

RESTARTS="$(docker inspect crm-voice-agent-app-1 --format '{{.RestartCount}}' 2>/dev/null)"
[ -n "$RESTARTS" ] && info "container restarts since creation: $RESTARTS"

printf '\n== exposure ==\n'
# Every non-loopback IPv4 address, not just en0/en1. Both of those are empty
# on Wi-Fi via some interfaces, and the old check then printed NOTHING AT ALL
# -- a skipped test that read exactly like a passed one. This is the second
# time this check has reported the wrong thing for want of a real address, so
# it now fails loudly when it cannot find one.
ADDRS="$(ifconfig 2>/dev/null | grep 'inet ' | grep -v '127.0.0.1' | awk '{print $2}')"
if [ -z "$ADDRS" ]; then
  bad "could not determine any non-loopback address — exposure NOT checked"
else
  # The app must be answering, or 'not reachable' proves nothing: a stopped
  # container refuses on every interface and looks like a pass.
  if ! curl -fsS -m 3 "http://127.0.0.1:${PORT}/healthz" >/dev/null 2>&1; then
    bad "app is not answering on loopback — exposure result would be meaningless"
  else
    exposed=0
    for ip in $ADDRS; do
      if curl -fsS -m 3 "http://${ip}:${PORT}/healthz" >/dev/null 2>&1; then
        bad "reachable at ${ip}:${PORT} — it should not be"
        exposed=1
      else
        info "refused at ${ip} ✓"
      fi
    done
    [ "$exposed" -eq 0 ] && ok "loopback only — every other interface refused"
  fi
fi

printf '\n== tunnel ==\n'
if command -v tailscale >/dev/null && tailscale status >/dev/null 2>&1; then
  HOST="$(tailscale status --json | python3 -c '
import json, sys
print((json.load(sys.stdin).get("Self") or {}).get("DNSName", "").rstrip("."))
')"
  info "tailnet name: ${HOST:-unknown}"
  # Captured first, then matched WITHOUT a pipe. `tailscale funnel status |
  # grep -q` reported "not published" even when Funnel was live: grep -q exits
  # on the first match, tailscale dies of SIGPIPE, and `set -o pipefail` turns
  # that into a failed pipeline. The false negative landed on exactly the
  # thing this script exists to watch.
  FUNNEL_STATUS="$(tailscale funnel status 2>/dev/null || true)"
  if [[ "$FUNNEL_STATUS" == *"https://"* ]]; then
    ok "Funnel is published"
    printf '%s\n' "$FUNNEL_STATUS" | sed 's/^/    /' | head -6
    # Pinned to the PUBLIC Funnel ingress, resolved by a public resolver.
    # Curling the hostname from this machine proves nothing: MagicDNS points
    # it at the tailnet address (100.x) and the request never leaves the
    # tailnet, so the check passed while the public path was untested. That is
    # the same shape of false pass the exposure check above once had.
    INGRESS="$(dig +short @8.8.8.8 "$HOST" 2>/dev/null | grep -E '^[0-9.]+$' | head -1)"
    if [ -z "$INGRESS" ]; then
      bad "public DNS does not resolve ${HOST} yet (can take 10 min the first time)"
    elif [[ "$INGRESS" == 100.* ]]; then
      bad "public DNS returns a tailnet address (${INGRESS}); Funnel is not fronting it"
    elif curl -fsS -m 15 --resolve "${HOST}:443:${INGRESS}"            "https://${HOST}/healthz" >/dev/null 2>&1; then
      ok "reachable from OUTSIDE via Funnel ingress ${INGRESS}"
    else
      bad "ingress ${INGRESS} did not serve https://${HOST}/healthz"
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
# Same pipefail/SIGPIPE trap as the Funnel check above: this reported "NOT
# held off" while pmset itself showed the assertion held.
ASSERTIONS="$(pmset -g assertions 2>/dev/null || true)"
# Held by WHOM matters. coreaudiod holds this assertion whenever audio is
# playing, so "1" on its own does not mean the demo's own hold is in place --
# it can disappear the moment a video stops.
# The hold must be OURS: a caffeinate whose parent is run-stable.sh or
# keepalive.sh. Checking only that "some caffeinate exists" reported a pass
# while the real holder was an unrelated `caffeinate -i -t 300` that expires
# in five minutes -- and our own child had been killed. Same false-pass shape
# as the exposure and Funnel checks.
OURS=""
for pid in $(pgrep -x caffeinate 2>/dev/null); do
  ppid="$(ps -o ppid= -p "$pid" 2>/dev/null | tr -d ' ')"
  [ -z "$ppid" ] && continue
  parent="$(ps -o command= -p "$ppid" 2>/dev/null)"
  case "$parent" in
    *run-stable.sh*|*keepalive.sh*) OURS="$pid (parent: $parent)" ;;
  esac
done

if [ -n "$OURS" ]; then
  ok "idle sleep is held off by our own caffeinate"
  info "$OURS"
elif [[ "$ASSERTIONS" =~ PreventUserIdleSystemSleep[[:space:]]+1 ]]; then
  bad "sleep IS held, but not by us -- it will lapse without warning"
  info "something else is holding it (audio, a timed caffeinate, Docker)."
  info "Start ours: ./run-stable.sh"
else
  bad "idle sleep is NOT held off — the demo will go unreachable"
  info "./run-stable.sh holds it while running"
fi
printf '\n'
