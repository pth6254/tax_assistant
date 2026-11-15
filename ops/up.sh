#!/usr/bin/env bash
# Builds and starts the services on any host (see ops/lib/platform.sh): a Windows PC with WSL, Linux or
# macOS, with Ollama installed on the host or run as a compose service. Usage:
#
#   ./ops/up.sh backend frontend      (no arguments: every default service)
#
# Before starting it checks that Ollama answers and has the models .env names, and afterwards that the
# backend container itself reaches Ollama (on Linux a host Ollama must listen on 0.0.0.0).
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd -- "${SCRIPT_DIR}/.." && pwd)"
cd "${PROJECT_DIR}"
# shellcheck source=lib/platform.sh
source "${SCRIPT_DIR}/lib/platform.sh"

PYTHON="$(tax_python)"
PLATFORM="$(tax_platform)"
export_ollama_address

if ollama_in_compose; then
  echo "[INFO] ${PLATFORM}: Ollama를 compose 서비스로 실행합니다 (docker-compose.ollama.yml)"
  docker compose up -d --wait ollama
fi
OLLAMA_URL="$(ollama_probe_url)"
if ollama_in_compose; then
  TARGET="tax_ollama 컨테이너"
else
  TARGET="${OLLAMA_WINDOWS_IP}"
fi
echo "[INFO] ${PLATFORM}: Ollama ${OLLAMA_URL} (컨테이너에서는 ollama.windows.host → ${TARGET})"

TAGS_FILE="$(mktemp)"
trap 'rm -f "${TAGS_FILE}"' EXIT
if ! curl -fsS --connect-timeout 3 --max-time 10 "${OLLAMA_URL}/api/tags" >"${TAGS_FILE}"; then
  echo "[ERROR] Ollama에 연결할 수 없습니다: ${OLLAMA_URL}" >&2
  echo "[INFO] Ollama가 실행 중인지, WSL이면 Windows의 OLLAMA_HOST=0.0.0.0과 방화벽을 확인하세요." >&2
  exit 1
fi

# .env의 모델 설정과 Ollama가 실제 보유한 모델을 함께 검증한다.
CHECK_RC=0
MISSING="$("${PYTHON}" - "${TAGS_FILE}" <<'PY'
import json
import sys

from dotenv import dotenv_values
from config import LLM_TASK_SETTINGS

settings = dotenv_values(".env")
with open(sys.argv[1], encoding="utf-8") as file:
    available = {m.get("name", "") for m in json.load(file).get("models", []) if m.get("name")}
required = [settings.get("EMBED_MODEL", "qwen3-embedding:4b")]
required.extend(task.model for task in LLM_TASK_SETTINGS.values() if task.provider == "ollama")
if settings.get("RERANK_MODEL"):
    required.append(settings["RERANK_MODEL"])
missing = [m for m in dict.fromkeys(required) if m not in available]
print(" ".join(missing))
raise SystemExit(3 if missing else 0)
PY
)" || CHECK_RC=$?
if [[ "$CHECK_RC" -ne 0 && "$CHECK_RC" -ne 3 ]]; then
  echo "[ERROR] .env의 모델 설정을 읽지 못했습니다(${PYTHON}에 requirements-dev.txt 설치 필요)" >&2
  exit 1
fi
if [[ "$CHECK_RC" -eq 3 ]]; then
  echo "[ERROR] Ollama 필수 모델이 없습니다: ${MISSING}" >&2
  for model in ${MISSING}; do
    echo "[INFO] $(ollama_pull_hint "${model}")" >&2
  done
  exit 1
fi
echo "[OK] Ollama 연결 및 필수 모델 확인 완료"

# A targeted backend rebuild otherwise leaves an exited optional Neo4j
# container stopped, even while GraphRAG remains enabled in the backend.
STARTS_BACKEND=false
if [[ $# -eq 0 ]]; then
  STARTS_BACKEND=true
else
  for service in "$@"; do
    if [[ "$service" == "backend" ]]; then
      STARTS_BACKEND=true
      break
    fi
  done
fi
if [[ "$STARTS_BACKEND" == true ]] && "${PYTHON}" - <<'PY'
import os
from dotenv import dotenv_values

settings = dotenv_values('.env')
current = str(os.getenv('GRAPH_RAG_ENABLED', settings.get('GRAPH_RAG_ENABLED') or 'false')).lower() == 'true'
history = str(os.getenv('HISTORY_GRAPH_RAG_ENABLED', settings.get('HISTORY_GRAPH_RAG_ENABLED') or 'true')).lower() == 'true'
raise SystemExit(0 if current or history else 1)
PY
then
  echo "[INFO] GraphRAG 사용 설정 감지: Neo4j 준비 상태 확인"
  docker compose up -d --wait neo4j
fi

docker compose up -d --build "$@"

# The host saw Ollama; check the container does too (a Linux host Ollama on 127.0.0.1 only is invisible).
if [[ "$STARTS_BACKEND" == true ]] && ! docker exec tax_backend python -c \
  "import urllib.request; urllib.request.urlopen('http://ollama.windows.host:11434/api/tags', timeout=5)" 2>/dev/null; then
  echo "[WARN] 백엔드 컨테이너가 Ollama(ollama.windows.host:11434)에 닿지 않습니다." >&2
  echo "[INFO] 호스트 Ollama라면 OLLAMA_HOST=0.0.0.0으로 다시 시작하세요. 질문 임베딩이 실패합니다." >&2
fi

echo
echo "[OK] Docker Compose 실행 완료"
docker compose ps
