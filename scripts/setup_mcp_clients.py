"""Register this project's tax-law MCP server (app/mcp_server.py) with the AI tools installed on this computer.

Run it from WSL, Linux or macOS in the project folder:

    python3 scripts/setup_mcp_clients.py            # show what would change (nothing is written)
    python3 scripts/setup_mcp_clients.py --apply    # write it (a file that existed is backed up first)
    python3 scripts/setup_mcp_clients.py --remove --apply

From WSL it sets up the Windows apps (they start the server with `wsl -e bash ops/mcp-stdio.sh`); add --here to set up
tools installed inside WSL instead. A tool is touched only when its folder exists, other servers in its file are kept,
and a file that is not plain JSON (for example one with comments) is skipped with a message rather than rewritten.
Claude Code keeps its own settings, so the command for it is printed instead (`claude mcp add …`).
"""
import argparse
import json
import os
import platform
import re
import shlex
import subprocess
import sys
from datetime import datetime
from pathlib import Path

NAME = "tax-law"
LAUNCHER = Path(__file__).resolve().parent.parent / "ops" / "mcp-stdio.sh"


def in_wsl() -> bool:
    try:
        return "microsoft" in Path("/proc/version").read_text().lower()
    except OSError:
        return False


def windows_dir(variable: str) -> Path | None:
    """A Windows folder (%USERPROFILE%, %APPDATA% …) as a WSL path."""
    try:
        raw = subprocess.run(["cmd.exe", "/c", f"echo %{variable}%"], capture_output=True, text=True,
                             timeout=10, cwd="/mnt/c").stdout.strip()
        return Path(subprocess.run(["wslpath", raw], capture_output=True, text=True, timeout=10).stdout.strip())
    except (OSError, subprocess.SubprocessError):
        return None


def server_command(windows: bool) -> tuple[str, list[str]]:
    if windows:
        return "wsl", ["-e", "bash", str(LAUNCHER)]
    return "bash", [str(LAUNCHER)]


def clients(home: Path, system: str, appdata: Path | None = None) -> list[dict]:
    """Each tool: where its MCP settings live, the folder that shows it is installed, and the file's shape."""
    if system == "Windows":
        app_support = appdata
    elif system == "Darwin":
        app_support = home / "Library" / "Application Support"
    else:
        app_support = home / ".config"
    found = []
    if app_support is not None and system != "Linux":
        found.append({"name": "Claude Desktop", "marker": app_support / "Claude",
                      "path": app_support / "Claude" / "claude_desktop_config.json", "kind": "mcpServers"})
    if app_support is not None:
        found.append({"name": "VS Code (GitHub Copilot)", "marker": app_support / "Code" / "User",
                      "path": app_support / "Code" / "User" / "mcp.json", "kind": "servers"})
    found += [
        {"name": "Cursor", "marker": home / ".cursor", "path": home / ".cursor" / "mcp.json", "kind": "mcpServers"},
        {"name": "Windsurf", "marker": home / ".codeium" / "windsurf",
         "path": home / ".codeium" / "windsurf" / "mcp_config.json", "kind": "mcpServers"},
        {"name": "Gemini CLI", "marker": home / ".gemini", "path": home / ".gemini" / "settings.json",
         "kind": "mcpServers"},
        {"name": "LM Studio", "marker": home / ".lmstudio", "path": home / ".lmstudio" / "mcp.json",
         "kind": "mcpServers"},
        {"name": "Codex", "marker": home / ".codex", "path": home / ".codex" / "config.toml", "kind": "toml"},
    ]
    return found


def entry(kind: str, command: str, args: list[str]) -> dict:
    return {"type": "stdio", "command": command, "args": args} if kind == "servers" else {"command": command, "args": args}


def update_json(text: str, kind: str, server: dict | None) -> str:
    """Add, replace (server given) or remove (None) our server; every other key stays as it was."""
    data = json.loads(text) if text.strip() else {}
    if not isinstance(data, dict):
        raise ValueError("top level is not an object")
    servers = data.setdefault(kind, {})
    if not isinstance(servers, dict):
        raise ValueError(f'"{kind}" is not an object')
    if server is None:
        servers.pop(NAME, None)
    else:
        servers[NAME] = server
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


TOML_HEADER = re.compile(r"^\s*\[", re.M)


def update_toml(text: str, command: str | None, args: list[str] | None) -> str:
    """Codex's config.toml: replace or drop our [mcp_servers.tax-law] table, leaving the rest byte for byte."""
    header = f"[mcp_servers.{NAME}]"
    lines = text.splitlines(keepends=True)
    kept, skipping = [], False
    for line in lines:
        stripped = line.strip()
        if stripped in {header, f'[mcp_servers."{NAME}"]'} or stripped.startswith(f"[mcp_servers.{NAME}."):
            skipping = True
            continue
        if skipping and TOML_HEADER.match(line):
            skipping = False
        if not skipping:
            kept.append(line)
    out = "".join(kept).rstrip("\n")
    if command is not None:
        block = f"{header}\ncommand = {json.dumps(command)}\nargs = {json.dumps(args, ensure_ascii=False)}\n"
        out = (out + "\n\n" if out else "") + block
    return out + ("\n" if out and not out.endswith("\n") else "")


def plan(client: dict, command: str, args: list[str], remove: bool) -> tuple[str, str | None]:
    """(status, new file text or None when nothing is written)."""
    if not client["marker"].is_dir():
        return "not installed", None
    path = client["path"]
    old = path.read_text(encoding="utf-8") if path.exists() else ""
    try:
        if client["kind"] == "toml":
            new = update_toml(old, None, None) if remove else update_toml(old, command, args)
        else:
            new = update_json(old, client["kind"], None if remove else entry(client["kind"], command, args))
    except (ValueError, json.JSONDecodeError) as exc:
        return f"skipped: {path} is not plain JSON ({exc}); add it by hand (docs/SETUP.md)", None
    if new == old or (remove and not old):
        return "already up to date", None
    return ("remove" if remove else "update" if old else "create"), new


def claude_code_command(command: str, args: list[str], remove: bool) -> str:
    if remove:
        return f"claude mcp remove -s user {NAME}"
    # Plain arguments, double-quoted only where needed: works in PowerShell, cmd and POSIX shells alike
    # (PowerShell 5.1 strips the quotes inside a JSON argument).
    quoted = " ".join(f'"{a}"' if " " in a else a for a in [command, *args])
    return f"claude mcp add -s user {NAME} -- {quoted}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--apply", action="store_true", help="write the changes (default: only show them)")
    parser.add_argument("--remove", action="store_true", help="take the server out again")
    parser.add_argument("--here", action="store_true", help="from WSL: set up tools inside WSL, not the Windows apps")
    options = parser.parse_args(argv)

    windows = in_wsl() and not options.here
    if windows:
        home, appdata, system = windows_dir("USERPROFILE"), windows_dir("APPDATA"), "Windows"
        if home is None:
            print("Windows 사용자 폴더를 찾지 못했습니다. --here로 WSL 안의 도구만 설정할 수 있습니다.", file=sys.stderr)
            return 1
    else:
        home, appdata, system = Path.home(), None, platform.system()
    command, args = server_command(windows)
    print(f"서버 명령: {command} {' '.join(shlex.quote(a) for a in args)}\n")

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    for client in clients(home, system, appdata):
        status, new = plan(client, command, args, options.remove)
        print(f"- {client['name']}: {status}" + (f" ({client['path']})" if new is not None else ""))
        if new is None or not options.apply:
            continue
        path = client["path"]
        if path.exists():
            backup = path.with_name(f"{path.name}.bak-{stamp}")
            backup.write_bytes(path.read_bytes())
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(new, encoding="utf-8")
    print(f"\n- Claude Code: 다음 명령을 {'Windows 터미널' if windows else '터미널'}에서 실행\n    "
          + claude_code_command(command, args, options.remove))
    if not options.apply:
        print("\n미리보기입니다. 쓰려면 --apply를 붙이세요.")
    else:
        print("\n각 도구를 다시 시작하면 tax-law 도구 6개가 보입니다. 백엔드가 켜져 있어야 합니다(./ops/up.sh backend).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
