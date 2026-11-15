#!/usr/bin/env bash
# Kept so existing commands keep working: the start script is now dev/docker-up.sh, which also runs on
# Linux and macOS and detects the WSL/Windows Ollama setup by itself.
exec "$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)/docker-up.sh" "$@"
