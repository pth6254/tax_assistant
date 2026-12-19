"""Register this project's tax-law MCP server (app/mcp_server.py) with the AI tools installed on this computer.

Run it from WSL, Linux or macOS in the project folder:

    python3 scripts/setup_mcp_clients.py            # show what would change (nothing is written)
    python3 scripts/setup_mcp_clients.py --apply    # write it (a file that existed is backed up first)
    python3 scripts/setup_mcp_clients.py --remove --apply

From WSL it sets up both sides: the Windows apps (they start the server with `wsl -e bash ops/mcp-stdio.sh`) and the
tools installed inside WSL (`bash ops/mcp-stdio.sh`); --here limits it to WSL. A tool is touched only when its folder
exists, other servers in its file are kept, and a file that is not plain JSON (for example one with comments) is skipped
with a message rather than rewritten. Claude Code and Hermes Agent keep their own settings and have their own
`mcp add` commands, so those commands are printed instead.

Formats follow each tool's documentation (checked 2026-12-19): JSON "mcpServers" (Claude Desktop, Cursor, Windsurf,
Gemini CLI, Qwen Code, LM Studio, Kiro, Cline, Roo Code), VS Code "servers", OpenCode "mcp.servers" with a local
command array, Codex [mcp_servers.<name>] in config.toml.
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
        extensions = app_support / "Code" / "User" / "globalStorage"
        found += [
            {"name": "Cline (VS Code)", "marker": extensions / "saoudrizwan.claude-dev",
             "path": extensions / "saoudrizwan.claude-dev" / "settings" / "cline_mcp_settings.json", "kind": "mcpServers"},
            {"name": "Roo Code (VS Code)", "marker": extensions / "rooveterinaryinc.roo-cline",
             "path": extensions / "rooveterinaryinc.roo-cline" / "settings" / "mcp_settings.json", "kind": "mcpServers"},
        ]
    opencode = home / ".config" / "opencode"
    found += [
        {"name": "OpenCode", "marker": opencode, "kind": "opencode",
         "path": opencode / "opencode.jsonc" if (opencode / "opencode.jsonc").exists() else opencode / "opencode.json"},
        {"name": "Qwen Code", "marker": home / ".qwen", "path": home / ".qwen" / "settings.json", "kind": "mcpServers"},
        {"name": "Kiro", "marker": home / ".kiro", "path": home / ".kiro" / "settings" / "mcp.json", "kind": "mcpServers"},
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


# Where each JSON format keeps its servers.
SERVER_KEYS = {"mcpServers": ("mcpServers",), "servers": ("servers",), "opencode": ("mcp", "servers")}


def entry(kind: str, command: str, args: list[str]) -> dict:
    if kind == "servers":
        return {"type": "stdio", "command": command, "args": args}
    if kind == "opencode":
        return {"type": "local", "command": [command, *args]}
    return {"command": command, "args": args}


def update_json(text: str, kind: str, server: dict | None) -> str:
    """Add, replace (server given) or remove (None) our server; every other key stays as it was."""
    data = json.loads(text) if text.strip() else {}
    if not isinstance(data, dict):
        raise ValueError("top level is not an object")
    if not text.strip() and kind == "opencode":
        data["$schema"] = "https://opencode.ai/config.json"
    servers = data
    for key in SERVER_KEYS[kind]:
        servers = servers.setdefault(key, {})
        if not isinstance(servers, dict):
            raise ValueError(f'"{key}" is not an object')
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


def _quoted(words: list[str]) -> str:
    # Double quotes only where needed: works in PowerShell, cmd and POSIX shells alike
    # (PowerShell 5.1 strips the quotes inside a JSON argument, so no JSON is passed on a command line).
    return " ".join(f'"{w}"' if " " in w else w for w in words)


def claude_code_command(command: str, args: list[str], remove: bool) -> str:
    if remove:
        return f"claude mcp remove -s user {NAME}"
    return f"claude mcp add -s user {NAME} -- {_quoted([command, *args])}"


def hermes_command(command: str, args: list[str], remove: bool) -> str:
    """Hermes Agent's own command (its docs: --args comes last); it saves to its config.yaml and lists the tools."""
    if remove:
        return f"hermes config edit   # mcp_servers 아래 {NAME} 항목을 지운다"
    return f"hermes mcp add {NAME} --command {_quoted([command])} --args {_quoted(args)}"


def setup_side(label: str, home: Path, system: str, appdata: Path | None, windows: bool, options, stamp: str) -> None:
    command, args = server_command(windows)
    print(f"[{label}] 서버 명령: {command} {' '.join(shlex.quote(a) for a in args)}")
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
    where = "Windows 터미널(PowerShell)" if windows else "이 터미널"
    print(f"- Claude Code(설치되어 있으면 {where}에서): {claude_code_command(command, args, options.remove)}")
    print(f"- Hermes Agent(설치되어 있으면 {where}에서): {hermes_command(command, args, options.remove)}\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--apply", action="store_true", help="write the changes (default: only show them)")
    parser.add_argument("--remove", action="store_true", help="take the server out again")
    parser.add_argument("--here", action="store_true", help="from WSL: only the tools inside WSL, not the Windows apps")
    options = parser.parse_args(argv)

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    if in_wsl() and not options.here:
        home, appdata = windows_dir("USERPROFILE"), windows_dir("APPDATA")
        if home is None:
            print("Windows 사용자 폴더를 찾지 못했습니다. --here로 WSL 안의 도구만 설정할 수 있습니다.", file=sys.stderr)
            return 1
        setup_side("Windows", home, "Windows", appdata, True, options, stamp)
    label = "WSL" if in_wsl() else platform.system()
    setup_side(label, Path.home(), "Linux" if in_wsl() else platform.system(), None, False, options, stamp)
    if not options.apply:
        print("미리보기입니다. 쓰려면 --apply를 붙이세요.")
    else:
        print("각 도구를 다시 시작하면 tax-law 도구 6개가 보입니다. 백엔드가 켜져 있어야 합니다(./ops/up.sh backend).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
