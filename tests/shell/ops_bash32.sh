#!/usr/bin/env bash
# Runs the ops scripts under bash 3.2, macOS's /bin/bash, with fake docker/curl/python3/git: only the
# shell flow is tested (syntax, set -u with no arguments, arrays, helpers, checksums, refusals).
# CI and locally:  docker run --rm -v "$PWD":/repo:ro bash:3.2 bash /repo/tests/shell/ops_bash32.sh
set -u
echo "bash $BASH_VERSION"
work="$(mktemp -d)"
mkdir -p "$work/repo" && cp -r /repo/ops /repo/dev "$work/repo/" && cd "$work/repo"
fake="$work/bin"; mkdir -p "$fake"
cat > "$fake/docker" <<'EOF'
#!/bin/sh
echo "docker $*" >> "$CALLS"
case "$*" in
  *psql*to_regclass*) echo "" ;;
  *"database dump"*) dir="$(echo "$*" | sed 's/.*-v \([^:]*\):\/dump.*/\1/')"; echo graph > "$dir/neo4j.dump" ;;
esac
exit 0
EOF
printf '#!/bin/sh\necho %s\n' "'{\"models\":[{\"name\":\"qwen3-embedding:4b\",\"digest\":\"abc123\"}]}'" > "$fake/curl"
printf '#!/bin/sh\ncat >/dev/null\necho abc123\n' > "$fake/python3"   # model check passes; digest parse
printf '#!/bin/sh\necho deadbeef\n' > "$fake/git"
chmod +x "$fake"/*
export PATH="$fake:$PATH" CALLS="$work/calls" TAX_PLATFORM=mac
printf 'NEO4J_PASSWORD=x\nEMBED_MODEL=qwen3-embedding:4b\n' > .env
fail=0
check() { if "$@" >"$work/out" 2>&1; then echo "ok   $*"; else echo "FAIL $*"; cat "$work/out"; fail=1; fi; }
called() { if grep -q "$1" "$CALLS"; then echo "ok   $2"; else echo "FAIL $2"; fail=1; fi; }

for f in ops/*.sh ops/lib/platform.sh dev/*.sh; do check bash -n "$f"; done
check bash -c 'source ops/lib/platform.sh; [ "$(ollama_container_address)" = host-gateway ] && [ "$(ollama_probe_url)" = http://127.0.0.1:11434 ]'
check ./ops/down.sh --dry-run
: > "$CALLS"; check ./ops/up.sh;                  called "compose up -d --build" "up.sh with no arguments"
: > "$CALLS"; check ./ops/up.sh backend frontend; called "compose up -d --build backend frontend" "up.sh with services"
: > "$CALLS"; check ./ops/export.sh;              called "database dump" "export dumps the graph"
t="$(ls -d transfer/*)"
check sh -c "cd '$t' && sha256sum -c SHA256SUMS"
: > "$CALLS"; check ./ops/import.sh "$t"
called "pg_restore" "import restores the database"; called "database load" "import loads the graph"
echo x >> "$t/neo4j.dump"
if ./ops/import.sh "$t" >/dev/null 2>&1; then echo "FAIL import accepted a damaged file"; fail=1; else echo "ok   import refuses a damaged file"; fi
exit $fail
