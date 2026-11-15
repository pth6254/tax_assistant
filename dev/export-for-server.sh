#!/usr/bin/env bash
# Packs what a new server needs and Git does not carry: the database, the Neo4j graph, the exact
# embedding model digest and a checksum list. Run in WSL on the current PC:
#
#   ./dev/export-for-server.sh            → transfer/YYYYMMDD-HHMM/
#
# Neo4j is stopped for its dump (a few minutes; graph search is unavailable meanwhile) and started again.
# Copy that folder and .env to the server (USB or scp; .env holds the API keys, so never through Git or
# chat), then run ./dev/import-on-server.sh there. Full steps: docs/SETUP.md "다른 PC로 옮기기".
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
cd "$root"
# shellcheck source=lib/platform.sh
source "$root/dev/lib/platform.sh"
export_ollama_address      # compose interpolates the whole file
PYTHON="$(tax_python)"
embed_model="$(grep -E '^EMBED_MODEL=' .env | cut -d= -f2- || true)"
embed_model="${embed_model:-qwen3-embedding:4b}"

out="$root/transfer/$(date +%Y%m%d-%H%M)"
mkdir -p "$out"

echo "[1/4] embedding model digest ($embed_model)"
# Stored vectors only match a server that runs the same weights (same quantization); import checks this.
digest="$(curl -fsS --max-time 10 "$(ollama_probe_url)/api/tags" | "$PYTHON" -c '
import json, sys
name = sys.argv[1]
print(next(m["digest"] for m in json.load(sys.stdin)["models"] if m["name"] == name))' "$embed_model")"
printf '%s %s\n' "$embed_model" "$digest" > "$out/EMBEDDING"

echo "[2/4] PostgreSQL dump (about 4 minutes)"
docker exec tax_pgvector pg_dump -U postgres -d tax_db -Fc > "$out/tax_db.dump.part"
mv "$out/tax_db.dump.part" "$out/tax_db.dump"

echo "[3/4] Neo4j dump (stopping tax_neo4j)"
docker compose stop neo4j
chmod 777 "$out"           # neo4j-admin writes as the neo4j user, not as you
trap 'docker compose start neo4j >/dev/null' EXIT
docker compose run --rm --no-deps -v "$out:/dump" neo4j neo4j-admin \
  database dump neo4j --to-path=/dump --overwrite-destination=true
docker compose start neo4j >/dev/null
trap - EXIT
chmod 755 "$out"

echo "[4/4] checksums"
git rev-parse HEAD > "$out/COMMIT"
(cd "$out" && tax_sha256 tax_db.dump neo4j.dump EMBEDDING COMMIT > SHA256SUMS)

echo
echo "[OK] $out ($(du -sh "$out" | cut -f1))"
echo "Copy this folder and .env to the server, then run there: ./dev/import-on-server.sh transfer/$(basename "$out")"
