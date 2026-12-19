#!/usr/bin/env bash
# MCP 클라이언트(Claude·Cursor·VS Code·Codex·Gemini CLI …)가 실행하는 명령(stdio).
# 표준 출력은 MCP 메시지 전용이므로 안내는 표준 오류로만 쓴다. 등록은 scripts/setup_mcp_clients.py가 한다.
set -u
if [ "$(docker inspect -f '{{.State.Running}}' tax_backend 2>/dev/null)" != "true" ]; then
  echo "tax-law MCP: tax_backend 컨테이너가 꺼져 있습니다. 프로젝트 폴더에서 ./ops/up.sh backend 로 켠 뒤 다시 연결하세요." >&2
  exit 1
fi
exec docker exec -i tax_backend python -m app.mcp_server
