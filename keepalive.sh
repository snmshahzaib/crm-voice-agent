#!/usr/bin/env bash
# What the LaunchAgent runs. Separate from run-stable.sh because a login agent
# needs different behaviour: no terminal, never exit, and tolerate Docker not
# being ready yet.
#
# Why this exists: the demo went down with a 502. Funnel was fine -- the
# DOCKER DAEMON was not running, so it was proxying to nothing, and
# `restart: unless-stopped` cannot help when the daemon itself is absent.
# Separately, the sleep hold lived in a terminal session, so it died with that
# session and the Mac was then free to sleep.
set -uo pipefail
cd "$(dirname "$0")"
PORT=8080

log() { printf '%s %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*"; }

# bash defers a trap until the current FOREGROUND child finishes, so a plain
# `sleep 60` made this up to a minute slow to answer a TERM -- launchd would
# have waited that long on every stop or restart. Backgrounding the sleep and
# `wait`ing on it lets the signal interrupt the wait and run the trap at once.
nap() {
  sleep "$1" &
  wait $! 2>/dev/null
}

log "keepalive starting"

# Hold off idle sleep for as long as this agent lives.
caffeinate -i -m &
CAFFEINATE_PID=$!
# The handler MUST exit. A bash trap returns to where it was interrupted, so
# an INT/TERM handler that only releases the hold leaves this looping forever
# with no sleep protection -- process still alive, so launchd's KeepAlive sees
# nothing wrong, and the Mac is free to sleep. Measured: TERM released the
# caffeinate and the script kept running.
cleanup() { kill "$CAFFEINATE_PID" 2>/dev/null; }
trap 'cleanup' EXIT
trap 'log "signalled; releasing the sleep hold"; cleanup; exit 0' INT TERM
log "sleep hold held by caffeinate pid $CAFFEINATE_PID"

while :; do
  if ! docker info >/dev/null 2>&1; then
    log "docker daemon is down; asking Docker Desktop to start"
    open -a Docker >/dev/null 2>&1 || log "could not launch Docker.app"
    nap 20
    continue
  fi

  if ! curl -fsS -m 10 "http://127.0.0.1:${PORT}/healthz" >/dev/null 2>&1; then
    log "app is not answering; bringing the container up"
    docker compose up -d >>/tmp/crm-keepalive-compose.log 2>&1 \
      || log "docker compose up failed (see /tmp/crm-keepalive-compose.log)"
    nap 15
    continue
  fi

  # Funnel config normally survives reboots, but re-publish if it is missing
  # rather than leaving a healthy app with no public URL.
  if command -v tailscale >/dev/null; then
    status="$(tailscale funnel status 2>/dev/null || true)"
    case "$status" in
      *"127.0.0.1:${PORT}"*) : ;;
      *) log "funnel is not published; re-publishing"
         tailscale funnel --bg "$PORT" >>/tmp/crm-keepalive-funnel.log 2>&1 \
           || log "could not publish funnel (see /tmp/crm-keepalive-funnel.log)" ;;
    esac
  fi

  nap 60
done
