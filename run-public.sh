#!/usr/bin/env bash
# Build, run, and put it on a public HTTPS URL with a Cloudflare quick tunnel.
#
# No Cloudflare account and no cost. The URL lives as long as this script does,
# which suits a scheduled demo; Cloud Run is the permanent option and needs
# billing enabled, which is the owner's decision.
set -euo pipefail

cd "$(dirname "$0")"

if [ ! -f .env ]; then
  printf 'FAILED: no .env. Copy .env.example and add a free OpenRouter key.\n' >&2
  exit 1
fi
if ! grep -q '^OPENROUTER_API_KEY=.\+' .env; then
  printf 'WARNING: OPENROUTER_API_KEY is empty. The browser automation and the\n' >&2
  printf '         live view will work; the agent will say honestly that it\n' >&2
  printf '         cannot reach a model.\n\n' >&2
fi
if ! grep -q '^OPENROUTER_MODEL=.\+' .env; then
  printf 'WARNING: OPENROUTER_MODEL is empty. Run:\n' >&2
  printf '           uv run python phase0/probe_models.py\n' >&2
  printf '         and set the model it recommends.\n\n' >&2
fi

command -v cloudflared >/dev/null || {
  printf 'FAILED: cloudflared is not installed.\n' >&2
  printf '  brew install cloudflared\n' >&2
  exit 1
}

printf '==> building\n'
docker compose build

printf '==> starting\n'
docker compose up -d

printf '==> waiting for the app to answer\n'
deadline=$(( $(date +%s) + 120 ))
until curl -fsS http://127.0.0.1:8080/healthz >/dev/null 2>&1; do
  if [ "$(date +%s)" -ge "$deadline" ]; then
    printf 'FAILED: the app did not become healthy.\n' >&2
    docker compose logs --tail 40 >&2
    exit 1
  fi
  sleep 2
done
curl -s http://127.0.0.1:8080/healthz | python3 -m json.tool

printf '\n==> opening a public HTTPS tunnel. The URL appears below.\n'
printf '    Ctrl-C closes the tunnel; `docker compose down` stops the app.\n\n'
exec cloudflared tunnel --url http://127.0.0.1:8080
