#!/usr/bin/env bash
# Install (or remove) a login agent that keeps the demo up without a terminal.
#
# Why you want this: the demo returned HTTP 502 once already. Funnel was fine;
# the DOCKER DAEMON was not running, so it was proxying to nothing -- and
# `restart: unless-stopped` cannot help when there is no daemon to do the
# restarting. The sleep hold had also been living in a terminal session, so it
# died with that session.
#
#   ./install-autostart.sh           install and start it
#   ./install-autostart.sh --remove  stop and remove it
#
# It needs no sudo: a LaunchAgent in your own ~/Library/LaunchAgents.
set -uo pipefail
cd "$(dirname "$0")"

LABEL="com.shahzaib.crm-voice-agent"
PLIST="$HOME/Library/LaunchAgents/${LABEL}.plist"
HERE="$(pwd)"

if [ "${1:-}" = "--remove" ]; then
  launchctl unload "$PLIST" 2>/dev/null
  rm -f "$PLIST"
  printf 'removed %s\n' "$PLIST"
  printf 'The container and Funnel are untouched. docker compose down to stop the app.\n'
  exit 0
fi

[ "${1:-}" = "" ] || { printf 'usage: %s [--remove]\n' "$0" >&2; exit 1; }

# Only one sleep holder at a time, or two caffeinates stack up pointlessly.
if pgrep -f 'run-stable.sh' >/dev/null 2>&1; then
  printf 'stopping the foreground run-stable.sh first\n'
  pkill -f 'run-stable.sh' 2>/dev/null
  sleep 2
fi

mkdir -p "$HOME/Library/LaunchAgents"
cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>${LABEL}</string>
  <key>ProgramArguments</key>
  <array>
    <string>/bin/bash</string>
    <string>${HERE}/keepalive.sh</string>
  </array>
  <key>WorkingDirectory</key><string>${HERE}</string>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>StandardOutPath</key><string>/tmp/crm-keepalive.log</string>
  <key>StandardErrorPath</key><string>/tmp/crm-keepalive.log</string>
  <key>EnvironmentVariables</key>
  <dict>
    <key>PATH</key><string>/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin</string>
  </dict>
</dict>
</plist>
EOF

plutil -lint "$PLIST" >/dev/null || { printf 'the generated plist is invalid\n' >&2; exit 1; }
launchctl unload "$PLIST" 2>/dev/null
launchctl load "$PLIST" || { printf 'launchctl load failed\n' >&2; exit 1; }

printf '\ninstalled %s\n' "$PLIST"
printf 'It starts at every login, restarts if it dies, starts Docker Desktop when\n'
printf 'the daemon is down, brings the container up, and republishes Funnel if it\n'
printf 'is missing. Log: /tmp/crm-keepalive.log\n\n'
printf 'Check it:    ./status.sh\n'
printf 'Watch it:    tail -f /tmp/crm-keepalive.log\n'
printf 'Remove it:   ./install-autostart.sh --remove\n\n'
printf 'Also set Docker Desktop to start at login (already done on this Mac):\n'
printf '  Docker Desktop -> Settings -> General -> Start Docker Desktop when you sign in\n'
