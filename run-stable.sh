#!/usr/bin/env bash
# Keep the demo publicly reachable for as long as this Mac is awake.
#
# Does three things the plain `run-public.sh` does not:
#
#   1. Prefers TAILSCALE FUNNEL, whose URL is stable across restarts. A
#      Cloudflare quick tunnel gets a NEW random hostname every time it
#      starts, so any link already sent to a recruiter dies with the process.
#   2. SUPERVISES the tunnel. If it drops, this restarts it rather than
#      leaving a dead URL, and writes the current one to .public-url.
#   3. Holds off sleep with `caffeinate`, because a sleeping Mac is an
#      unreachable demo and that is the single likeliest way this goes wrong.
#
# Ctrl-C stops the tunnel and releases the sleep hold. The container keeps
# running; `docker compose down` stops it.
set -uo pipefail

cd "$(dirname "$0")"
URL_FILE=".public-url"

say() { printf '\n==> %s\n' "$*"; }
fail() { printf 'FAILED: %s\n' "$*" >&2; exit 1; }

[ -f .env ] || fail "no .env. Copy .env.example and add GROQ_API_KEY."
grep -q '^GROQ_API_KEY=.\+' .env || grep -q '^OPENROUTER_API_KEY=.\+' .env \
  || fail "no model provider key in .env."

# ---------------------------------------------------------------------------
# The app
# ---------------------------------------------------------------------------
say 'starting the app'
docker compose up -d --build || fail "the container did not start"

printf '  waiting for /healthz'
deadline=$(( $(date +%s) + 180 ))
until curl -fsS http://127.0.0.1:8080/healthz >/dev/null 2>&1; do
  [ "$(date +%s)" -lt "$deadline" ] || { printf '\n'; docker compose logs --tail 40 >&2; fail "never became healthy"; }
  printf '.'; sleep 2
done
printf ' ok\n'
curl -s http://127.0.0.1:8080/healthz | python3 -m json.tool 2>/dev/null | head -12

# ---------------------------------------------------------------------------
# Keep the machine awake
# ---------------------------------------------------------------------------
# `-i` prevents idle sleep, `-m` keeps the disk awake. It does NOT stop a lid
# close on battery, which is the one case nothing here can prevent.
caffeinate -i -m &
CAFFEINATE_PID=$!
say "holding off sleep (caffeinate pid $CAFFEINATE_PID)"

cleanup() {
  printf '\n==> stopping\n'
  kill "$CAFFEINATE_PID" 2>/dev/null
  kill "${TUNNEL_PID:-0}" 2>/dev/null
  rm -f "$URL_FILE"
}
trap cleanup EXIT INT TERM

# ---------------------------------------------------------------------------
# The tunnel
# ---------------------------------------------------------------------------
tailscale_ready() {
  command -v tailscale >/dev/null || return 1
  tailscale status >/dev/null 2>&1 || return 1
  return 0
}

if tailscale_ready; then
  HOSTNAME_TS="$(tailscale status --json 2>/dev/null \
    | python3 -c 'import json,sys; print((json.load(sys.stdin).get("Self") or {}).get("DNSName","").rstrip("."))')"
  say "using Tailscale Funnel (stable URL)"
  tailscale funnel --bg 8080 >/dev/null 2>&1 \
    || fail "tailscale funnel refused. Enable HTTPS and Funnel for this tailnet in the admin console, then re-run."
  URL="https://${HOSTNAME_TS}"
  printf '%s\n' "$URL" > "$URL_FILE"
  printf '\n  PUBLIC URL (stable): %s\n' "$URL"
  printf '  It survives restarts of this script and of the Mac.\n'
  printf '\n  Ctrl-C to take it down.\n'
  # Funnel runs in the Tailscale daemon, so there is no child process to
  # supervise -- just hold the sleep lock open.
  while :; do sleep 60; done
fi

command -v cloudflared >/dev/null \
  || fail "neither Tailscale nor cloudflared is available. brew install cloudflared"

say 'using a Cloudflare quick tunnel (URL changes on every restart)'
printf '  For a stable URL, see HOSTING.md -- it is two commands.\n'

while :; do
  LOG="$(mktemp)"
  cloudflared tunnel --url http://127.0.0.1:8080 > "$LOG" 2>&1 &
  TUNNEL_PID=$!

  URL=""
  for _ in $(seq 1 30); do
    sleep 2
    URL="$(grep -oE 'https://[a-z0-9-]+\.trycloudflare\.com' "$LOG" | head -1)"
    [ -n "$URL" ] && break
  done

  if [ -z "$URL" ]; then
    printf 'the tunnel did not report a URL; retrying\n' >&2
    kill "$TUNNEL_PID" 2>/dev/null
    sleep 5
    continue
  fi

  printf '%s\n' "$URL" > "$URL_FILE"
  printf '\n  PUBLIC URL: %s\n' "$URL"
  printf '  Written to %s. Ctrl-C to take it down.\n\n' "$URL_FILE"

  # Supervise. A dropped quick tunnel means a dead link, so it is restarted --
  # and the new URL is printed, because it WILL be a different one.
  wait "$TUNNEL_PID"
  printf '\nthe tunnel exited; restarting it. The URL will change.\n' >&2
  rm -f "$LOG"
  sleep 3
done
