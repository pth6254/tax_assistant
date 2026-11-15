#!/usr/bin/env bash
# Restores a folder made by ops/export.sh on a new server: a Windows PC with WSL, Linux or
# macOS (ops/lib/platform.sh). Run from the cloned repository (in WSL on Windows), with .env in place:
#
#   ./ops/import.sh transfer/YYYYMMDD-HHMM
#
# It refuses to run when the checksums differ, when Ollama's embedding model is not the exact same
# weights (stored vectors would no longer match new question vectors), or when the database already
# holds law data (pass --force to overwrite it). Full steps: docs/SETUP.md "다른 PC로 옮기기".
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
cd "$root"
# shellcheck source=lib/platform.sh
source "$root/ops/lib/platform.sh"

dir="${1:?usage: ./ops/import.sh transfer/YYYYMMDD-HHMM [--force]}"
force="${2:-}"
dir="$(cd "$dir" && pwd)"
[[ -f .env ]] || { echo "[ERROR] .env is missing: copy it from the old PC first" >&2; exit 1; }

echo "[1/5] checksums"
(cd "$dir" && tax_sha256_check SHA256SUMS) || { echo "[ERROR] checksums differ: copy the folder again" >&2; exit 1; }
[[ "$(cat "$dir/COMMIT")" == "$(git rev-parse HEAD)" ]] ||
  echo "[WARN] code commit differs from the exported one ($(cat "$dir/COMMIT")); migrations will bring the schema forward"

echo "[2/5] embedding model"
export_ollama_address
PYTHON="$(tax_python)"
ollama_in_compose && docker compose up -d --wait ollama
url="$(ollama_probe_url)"
read -r model want < "$dir/EMBEDDING"
have="$(curl -fsS --max-time 10 "$url/api/tags" | "$PYTHON" -c '
import json, sys
print(next((m["digest"] for m in json.load(sys.stdin)["models"] if m["name"] == sys.argv[1]), ""))' "$model")" || {
  echo "[ERROR] Ollama is not reachable at $url" >&2; exit 1; }
if [[ "$have" != "$want" ]]; then
  echo "[ERROR] $model here is ${have:-missing}, the stored vectors were made with $want." >&2
  echo "        $(ollama_pull_hint "$model"), then check the digest matches before importing." >&2
  exit 1
fi

echo "[3/5] PostgreSQL restore"
docker compose up -d --wait postgres
# Two queries: PostgreSQL resolves table names before running, so one query naming law_articles fails
# on the empty database of a new server.
rows=0
if [[ -n "$(docker exec tax_pgvector psql -U postgres -d tax_db -tAc "SELECT to_regclass('public.law_articles')")" ]]; then
  rows="$(docker exec tax_pgvector psql -U postgres -d tax_db -tAc "SELECT count(*) FROM law_articles")"
fi
if [[ "$rows" != "0" && "$force" != "--force" ]]; then
  echo "[ERROR] tax_db already has $rows law articles; pass --force to replace it" >&2; exit 1
fi
# A fresh database instead of pg_restore --clean: on an empty database --clean fails on the placeholder
# views pg_dump writes for its drop phase (schema law_history does not exist yet).
docker exec tax_pgvector dropdb -U postgres --if-exists --force tax_db
docker exec tax_pgvector createdb -U postgres tax_db
docker exec -i tax_pgvector pg_restore -U postgres -d tax_db --no-owner < "$dir/tax_db.dump"

echo "[4/5] Neo4j load"
docker compose stop neo4j >/dev/null 2>&1 || true
docker compose run --rm --no-deps -v "$dir:/dump" neo4j neo4j-admin \
  database load neo4j --from-path=/dump --overwrite-destination=true

echo "[5/5] start services"
./ops/up.sh backend frontend

echo
echo "[OK] restored. Check before opening it to anyone:"
echo "  curl -fsS http://localhost:3001/api/health/ready"
echo "  docker exec -w /app -e PYTHONPATH=/app tax_backend python scripts/check_vector_identity.py"
echo "  docker exec -w /app -e PYTHONPATH=/app tax_backend python scripts/audit_law_data.py"
