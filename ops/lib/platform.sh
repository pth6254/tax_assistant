# Shared by the ops/*.sh scripts (and dev/ experiments): which kind of host this is, where its Ollama is, and the few commands
# that differ between Linux and macOS. Source it after `cd` to the project root:
#
#   source "$(dirname "$0")/lib/platform.sh"
#
# Hosts:
#   wsl    Windows PC, Docker inside WSL2, Ollama installed on Windows (the original setup)
#   linux  Docker Engine on Linux, Ollama installed on the host (OLLAMA_HOST=0.0.0.0)
#   mac    Docker Desktop on macOS, Ollama installed on the Mac (uses the GPU through Metal)
# Any of them can instead run Ollama as a compose service (docker-compose.ollama.yml), switched on by
# COMPOSE_FILE=docker-compose.yml:docker-compose.ollama.yml in .env.
#
# The backend container always calls http://ollama.windows.host:11434. OLLAMA_WINDOWS_IP keeps its old
# name and is the address compose maps that name to: the Windows IP under WSL, Docker's `host-gateway`
# on Linux and macOS. Written for bash 3.2 (macOS) without Linux-only tools.

tax_platform() {
  if [[ -n "${TAX_PLATFORM:-}" ]]; then
    echo "$TAX_PLATFORM"
  elif grep -qi microsoft "${TAX_PROC_VERSION:-/proc/version}" 2>/dev/null; then
    echo wsl
  elif [[ "$(uname -s)" == "Darwin" ]]; then
    echo mac
  else
    echo linux
  fi
}

# True when .env (or the environment) adds docker-compose.ollama.yml to the compose files.
ollama_in_compose() {
  local files="${COMPOSE_FILE:-}"
  if [[ -z "$files" && -f .env ]]; then
    files="$(grep -E '^COMPOSE_FILE=' .env | tail -n 1 | cut -d= -f2- | tr -d '"'"'" || true)"
  fi
  [[ "$files" == *docker-compose.ollama.yml* ]]
}

windows_host_ip() {
  ip -4 route show default 2>/dev/null | awk 'NR == 1 { print $3 }'
}

# The address the backend container reaches Ollama at (value for OLLAMA_WINDOWS_IP).
ollama_container_address() {
  if ollama_in_compose; then
    echo 127.0.0.1            # unused: the override points ollama.windows.host at the Ollama container
    return
  fi
  case "$(tax_platform)" in
    wsl)
      local address
      address="$(windows_host_ip)"
      if [[ -z "$address" ]]; then
        echo "[ERROR] WSL에서 Windows 호스트 IP를 찾지 못했습니다." >&2
        return 1
      fi
      echo "$address" ;;
    *) echo host-gateway ;;
  esac
}

# The Ollama URL as seen from this shell (to check the models before starting the backend).
ollama_probe_url() {
  if ! ollama_in_compose && [[ "$(tax_platform)" == "wsl" ]]; then
    echo "http://$(windows_host_ip):11434"
  else
    echo "http://127.0.0.1:11434"
  fi
}

# How to fetch a model on this host, for error messages.
ollama_pull_hint() {
  if ollama_in_compose; then
    echo "docker compose exec ollama ollama pull $1"
  elif [[ "$(tax_platform)" == "wsl" ]]; then
    echo "Windows에서: ollama pull $1"
  else
    echo "ollama pull $1"
  fi
}

# Sets OLLAMA_WINDOWS_IP for compose unless the caller already did.
export_ollama_address() {
  if [[ -z "${OLLAMA_WINDOWS_IP:-}" ]]; then
    OLLAMA_WINDOWS_IP="$(ollama_container_address)" || return 1
  fi
  export OLLAMA_WINDOWS_IP
}

# The project's Python with its requirements: TAX_VENV, venv-wsl (WSL), .venv or venv, else python3.
tax_python() {
  local dir
  for dir in "${TAX_VENV:-}" venv-wsl .venv venv; do
    if [[ -n "$dir" && -x "$dir/bin/python" ]]; then
      echo "$dir/bin/python"
      return
    fi
  done
  if command -v python3 >/dev/null 2>&1; then
    command -v python3
    return
  fi
  echo "[ERROR] Python 가상환경이 없습니다: python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt" >&2
  return 1
}

# sha256sum on Linux, shasum on macOS; same file format.
tax_sha256() {
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum "$@"
  else
    shasum -a 256 "$@"
  fi
}

# Only -c: GNU, busybox (Alpine) and macOS shasum all take it; their quiet flags differ.
tax_sha256_check() {
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum -c "$1" >/dev/null 2>&1
  else
    shasum -a 256 -c "$1" >/dev/null 2>&1
  fi
}
