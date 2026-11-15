#!/usr/bin/env bash
# Opens this machine's service (http://localhost:3001) to the internet through a Cloudflare quick tunnel,
# on Linux, macOS or WSL (on Windows itself use dev/share-tunnel.ps1). The printed https://….trycloudflare.com
# address changes every time; Ctrl+C closes it. Install cloudflared first (brew install cloudflared, or the
# package from Cloudflare). Before running: ./dev/docker-up.sh backend frontend.
set -euo pipefail
command -v cloudflared >/dev/null 2>&1 || { echo "[ERROR] cloudflared not found" >&2; exit 1; }
curl -fsS --max-time 5 http://localhost:3001/api/health/ready >/dev/null ||
  { echo "[ERROR] The service is not ready on http://localhost:3001. Start it first." >&2; exit 1; }
exec cloudflared tunnel --no-autoupdate --url http://localhost:3001
