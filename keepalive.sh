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

# `docker` HANGS when the daemon is wedged -- the socket exists and nothing
# answers -- and a hang in a launchd agent stalls this whole loop. macOS has
# no timeout(1), so bound it here.
bounded() {
  local secs="$1"; shift
  "$@" >/dev/null 2>&1 &
  local pid=$! w=0
  while kill -0 "$pid" 2>/dev/null; do
    if [ "$w" -ge "$secs" ]; then
      kill -9 "$pid" 2>/dev/null
      wait "$pid" 2>/dev/null
      return 124
    fi
    sleep 1
    w=$((w + 1))
  done
  wait "$pid"
}

daemon_up() { bounded 15 docker ps; }

# Starting the Docker ENGINE is not what `open -a Docker` does. Measured: with
# Docker Desktop's UI already running, `open -a Docker` merely opened the
# dashboard (the process shows `--reason=open-tray`) and the engine never
# started -- this agent retried for nine minutes and got nowhere, and the
# recovery had to be done by hand.
#
# `docker desktop start` is the supported way (Docker Desktop 4.37+). It has
# its own trap: when the UI is up but the engine is wedged it answers "Docker
# Desktop is already running" and does nothing. A stop-then-start clears that,
# and is what actually unwedged it, so that is the second attempt.
start_docker() {
  DOCKER_ATTEMPTS=$((DOCKER_ATTEMPTS + 1))
  if ! command -v docker >/dev/null 2>&1; then
    log "docker CLI not on PATH; cannot start the engine"
    return 1
  fi

  if [ "$DOCKER_ATTEMPTS" -ge 3 ]; then
    log "engine still down after $DOCKER_ATTEMPTS tries; stop-then-start to clear a wedged UI"
    bounded 90 docker desktop stop
    nap 5
    DOCKER_ATTEMPTS=0
  fi

  if bounded 120 docker desktop start; then
    log "docker desktop start returned"
  else
    log "docker desktop start timed out or is unavailable; falling back to open -a Docker"
    bounded 20 open -a Docker || log "could not launch Docker.app either"
  fi
}
DOCKER_ATTEMPTS=0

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
  if ! daemon_up; then
    log "docker daemon is down (attempt $((DOCKER_ATTEMPTS + 1)))"
    start_docker
    nap 20
    continue
  fi
  DOCKER_ATTEMPTS=0

  if ! curl -fsS -m 10 "http://127.0.0.1:${PORT}/healthz" >/dev/null 2>&1; then
    log "app is not answering; bringing the container up"
    bounded 180 docker compose up -d \
      || log "docker compose up failed or timed out"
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
