#!/usr/bin/env bash
# Keep the demo publicly reachable for as long as this Mac is awake.
#
# Three things a plain Cloudflare quick-tunnel script does not do:
#
#   1. REQUIRES Tailscale Funnel, whose URL is stable across restarts. A
#      Cloudflare quick tunnel gets a new random hostname every time it starts,
#      so a link already sent to a recruiter dies with the process. That is the
#      failure worth preventing, so a quick tunnel has to be asked for by name
#      with --allow-quick-tunnel and is labelled local-testing-only.
#   2. Supervises the tunnel, and writes the live URL to .public-url.
#   3. Holds off idle sleep with `caffeinate`, because a sleeping Mac is an
#      unreachable demo and that is the likeliest way this goes wrong.
#
# Ctrl-C releases the SLEEP HOLD only. The Funnel config lives in tailscaled
# and the container is detached, so both keep running and the URL keeps
# working -- which is what you want for a demo link, and means the Mac will
# sleep again once this exits. `tailscale funnel --off 8080` unpublishes;
# `docker compose down` stops the app.
set -uo pipefail

cd "$(dirname "$0")"
URL_FILE=".public-url"
PORT=8080

say() { printf '\n==> %s\n' "$*"; }
fail() { printf 'FAILED: %s\n' "$*" >&2; exit 1; }

ALLOW_QUICK=0
for arg in "$@"; do
  case "$arg" in
    --allow-quick-tunnel) ALLOW_QUICK=1 ;;
    *) fail "unknown argument $arg (only --allow-quick-tunnel)" ;;
  esac
done

[ -f .env ] || fail "no .env. Copy .env.example and add GROQ_API_KEY."
grep -q '^GROQ_API_KEY=.\+' .env || grep -q '^OPENROUTER_API_KEY=.\+' .env \
  || fail "no model provider key in .env."

# macOS ships no `timeout(1)`, and it is needed here: `tailscale funnel --bg`
# does NOT fail fast when the tailnet cannot serve it. It blocks and retries,
# and the first version of this script hung for ten minutes instead of saying
# why.
with_timeout() {
  local seconds="$1"; shift
  "$@" &
  local pid=$! waited=0
  while kill -0 "$pid" 2>/dev/null; do
    if [ "$waited" -ge "$seconds" ]; then
      kill -9 "$pid" 2>/dev/null
      wait "$pid" 2>/dev/null
      return 124
    fi
    sleep 1
    waited=$((waited + 1))
  done
  wait "$pid"
}

# ---------------------------------------------------------------------------
# The app
# ---------------------------------------------------------------------------
say 'starting the app'
docker compose up -d --build || fail "the container did not start"

printf '  waiting for /healthz'
deadline=$(( $(date +%s) + 180 ))
until curl -fsS "http://127.0.0.1:${PORT}/healthz" >/dev/null 2>&1; do
  if [ "$(date +%s)" -ge "$deadline" ]; then
    printf '\n'
    docker compose logs --tail 40 >&2
    fail "never became healthy"
  fi
  printf '.'
  sleep 2
done
printf ' ok\n'
curl -s "http://127.0.0.1:${PORT}/healthz" | python3 -c '
import json, sys
d = json.load(sys.stdin)
print("  providers:", d["providers"], " primary:", d["model"])
' 2>/dev/null || true

# ---------------------------------------------------------------------------
# Keep the machine awake
# ---------------------------------------------------------------------------
# `-i` prevents idle sleep, `-m` keeps the disk awake. It does NOT stop a lid
# close on battery, and nothing can.
caffeinate -i -m &
CAFFEINATE_PID=$!
say "holding off idle sleep (caffeinate pid $CAFFEINATE_PID)"

CLEANED=0
cleanup() {
  # Guarded: the trap covers EXIT as well as INT and TERM, so without this it
  # ran several times and printed "stopping" once per signal.
  [ "$CLEANED" -eq 1 ] && return
  CLEANED=1
  printf '\n==> releasing the sleep hold (tunnel and container stay up)\n'
  kill "$CAFFEINATE_PID" 2>/dev/null
  # NOT `kill "${TUNNEL_PID:-0}"`. When TUNNEL_PID is unset -- which is every
  # Funnel run, since Funnel has no child process to supervise -- that expands
  # to `kill 0`, and pid 0 means EVERY PROCESS IN THIS PROCESS GROUP. A
  # cleanup handler that signals its own process group is a cleanup handler
  # that can take the caller down with it.
  [ -n "${TUNNEL_PID:-}" ] && [ "${TUNNEL_PID:-0}" -gt 0 ] \
    && kill "$TUNNEL_PID" 2>/dev/null
  # $URL_FILE is deliberately NOT removed: the Funnel config outlives this
  # process, so the URL in it is still correct and still serving. Deleting it
  # would say the opposite.
}
# INT and TERM must EXIT, not just clean up. A bash trap returns to where it
# was interrupted, so the old handler released the sleep hold and then dropped
# straight back into the hold loop below -- a process that looks alive and
# protects nothing. That is why `install-autostart.sh` could not stand this
# script down: its pkill killed the caffeinate and left two of these looping.
trap cleanup EXIT
trap 'cleanup; exit 0' INT TERM

# ---------------------------------------------------------------------------
# The tunnel
# ---------------------------------------------------------------------------
explain_funnel_refusal() {
  # Echo whichever reason Tailscale gave, including its own one-click enable
  # URL. Better than hand-written admin-console paths: those were a guess, and
  # are one console redesign away from being wrong.
  local out="$1" link
  link="$(printf '%s' "$out" | grep -oE 'https://login\.tailscale\.com/[^ ]+' | head -1 || true)"

  printf '\n' >&2
  if [[ "$out" == *'Funnel is not enabled'* ]]; then
    printf 'Funnel is not enabled for this tailnet yet. Both steps, free, no card.\n\n' >&2
    # HTTPS certificates are a PREREQUISITE, and the Funnel link alone cannot
    # satisfy it -- `tailscale cert` answered "your Tailscale account does not
    # support getting TLS certs" while the funnel command was still only
    # saying "Funnel is not enabled". Enabling Funnel first appears to work and
    # then does nothing, so the order is printed explicitly.
    printf '  1. Enable HTTPS (do this FIRST -- Funnel cannot work without it):\n' >&2
    printf '       https://login.tailscale.com/admin/dns\n' >&2
    printf '       The "HTTPS Certificates" panel, then Enable HTTPS.\n\n' >&2
    printf '  2. Then enable Funnel for this machine:\n' >&2
    printf '       %s\n\n' "${link:-https://login.tailscale.com/admin/settings/features}" >&2
    printf '  Check step 1 worked before step 2:\n' >&2
    printf '       tailscale cert %s\n\n' "${HOST_TS:-<machine>.<tailnet>.ts.net}" >&2
  # `${out,,}` would be cleaner but macOS ships bash 3.2, where it is a
  # runtime "bad substitution" that `bash -n` does not catch.
  elif [[ "$(printf '%s' "$out" | tr 'A-Z' 'a-z')" == *'tls cert'* \
       || "$(printf '%s' "$out" | tr 'A-Z' 'a-z')" == *certificate* ]]; then
    printf 'This tailnet cannot issue TLS certificates, which Funnel needs.\n' >&2
    printf 'Enable HTTPS, then re-run:\n\n' >&2
    printf '    %s\n\n' "${link:-https://login.tailscale.com/admin/dns}" >&2
  else
    return 1
  fi
  printf 'Then run this script again.\n' >&2
  printf 'First-time DNS propagation can take up to 10 minutes.\n\n' >&2
  printf 'For LOCAL testing only, a disposable URL:\n' >&2
  printf '    ./run-stable.sh --allow-quick-tunnel\n\n' >&2
  return 0
}

if command -v tailscale >/dev/null && tailscale status >/dev/null 2>&1; then
  HOST_TS="$(tailscale status --json 2>/dev/null | python3 -c '
import json, sys
print((json.load(sys.stdin).get("Self") or {}).get("DNSName", "").rstrip("."))
')"
  [ -n "$HOST_TS" ] || fail "tailscale is running but reports no DNS name"

  say "using Tailscale Funnel (stable URL)"

  # Is it already published? Funnel config lives in tailscaled and SURVIVES
  # reboots, so after the first successful run this is the normal path.
  #
  # Checked before anything is configured, because the foreground preflight
  # below genuinely publishes the funnel while it runs and leaves that config
  # behind when killed -- after which `funnel --bg` fails with "listener
  # already exists for port 443" and the script called a working tunnel a
  # failure.
  funnel_published() {
    local status
    status="$(tailscale funnel status 2>/dev/null || true)"
    [[ "$status" == *"https://${HOST_TS}"* && "$status" == *"127.0.0.1:${PORT}"* ]]
  }

  announce_url() {
    URL="https://${HOST_TS}"
    printf '%s\n' "$URL" > "$URL_FILE"
    printf '\n  PUBLIC URL (stable): %s\n' "$URL"
    printf '  Unchanged by restarting this script, the container or the Mac.\n'
    printf '\n  Ctrl-C releases the sleep hold. The tunnel and container stay up.\n'
    # Funnel runs inside the Tailscale daemon, so there is no child process to
    # supervise. This loop only holds the sleep lock open.
    #
    # The sleep is backgrounded and waited on because bash defers a trap until
    # the current foreground child finishes -- a plain `sleep 60` made Ctrl-C
    # and TERM up to a minute slow to land.
    while :; do
      sleep 60 &
      wait $! 2>/dev/null
    done
  }

  if funnel_published; then
    printf '  already published\n'
    announce_url
  fi

  # `tailscale funnel --bg` does NOT report a refusal. When Funnel is not
  # permitted for the tailnet it BLOCKS AND RETRIES, writing nothing at all --
  # so the watchdog fired on an EMPTY /tmp/funnel.out and the one thing worth
  # printing, Tailscale's own one-click enable link, was lost. Measured: the
  # foreground form prints that refusal in about a second.
  #
  # So ask in the foreground first, and only commit to --bg once Funnel is
  # known to be permitted.
  funnel_preflight() {
    : > /tmp/funnel.out
    tailscale funnel "$PORT" >/tmp/funnel.out 2>&1 &
    local probe=$! waited=0
    while [ "$waited" -lt 12 ]; do
      [ -s /tmp/funnel.out ] && break
      sleep 1
      waited=$((waited + 1))
    done
    kill -9 "$probe" 2>/dev/null
    wait "$probe" 2>/dev/null
  }

  funnel_preflight
  FUNNEL_OUT="$(cat /tmp/funnel.out 2>/dev/null)"

  # Both outcomes print something, so the success string is what distinguishes
  # them -- never the exit status, which the kill above decides.
  if [[ "$FUNNEL_OUT" != *'Available on the internet'* ]]; then
    printf '\n%s\n' "$FUNNEL_OUT" >&2
    explain_funnel_refusal "$FUNNEL_OUT" && exit 1
    fail "tailscale funnel did not come up, and did not say why."
  fi

  # The preflight published it. Confirm from the daemon rather than from the
  # probe's exit status, which the kill decided.
  if funnel_published; then
    announce_url
  fi

  if with_timeout 25 tailscale funnel --bg "$PORT" >/tmp/funnel.out 2>&1 && funnel_published; then
    announce_url
  fi

  printf '\n%s\n' "$(cat /tmp/funnel.out 2>/dev/null)" >&2
  fail "Funnel is permitted but did not end up published on port ${PORT}."
fi

if [ "$ALLOW_QUICK" -ne 1 ]; then
  fail "Tailscale is not running, and a random quick-tunnel URL is not an
       acceptable substitute for a submission. Start it with:
         sudo brew services start tailscale && tailscale up
       Or, for local testing only:
         ./run-stable.sh --allow-quick-tunnel"
fi

command -v cloudflared >/dev/null || fail "cloudflared is not installed."

say 'using a Cloudflare quick tunnel -- LOCAL TESTING ONLY'
printf '  This URL is random and dies with this process. Do not send it to anyone.\n'

while :; do
  LOG="$(mktemp)"
  cloudflared tunnel --url "http://127.0.0.1:${PORT}" > "$LOG" 2>&1 &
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
  printf '\n  PUBLIC URL (disposable): %s\n' "$URL"
  printf '  Written to %s. Ctrl-C to take it down.\n\n' "$URL_FILE"

  # A dropped quick tunnel is a dead link, so it is restarted -- and the new
  # URL printed, because it WILL be different.
  wait "$TUNNEL_PID"
  printf '\nthe tunnel exited; restarting it. The URL will change.\n' >&2
  rm -f "$LOG"
  sleep 3
done
