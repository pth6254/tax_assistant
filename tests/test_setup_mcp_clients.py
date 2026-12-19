"""Registering the MCP server with AI tools: other settings survive, nothing is written without --apply, undo works."""
import importlib.util
import json
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location(
    "setup_mcp_clients", Path(__file__).parent.parent / "scripts" / "setup_mcp_clients.py")
setup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(setup)

CMD, ARGS = setup.server_command(windows=True)


def test_windows_apps_start_the_launcher_through_wsl():
    assert CMD == "wsl" and ARGS[:2] == ["-e", "bash"] and ARGS[2].endswith("ops/mcp-stdio.sh")
    assert setup.server_command(windows=False) == ("bash", [ARGS[2]])
    assert Path(ARGS[2]).read_bytes().count(b"\r") == 0          # bash would fail on Windows line endings


def test_json_merge_keeps_other_servers_and_settings_and_can_undo():
    old = json.dumps({"theme": "dark", "mcpServers": {"other": {"command": "x"}}})
    added = setup.update_json(old, "mcpServers", setup.entry("mcpServers", CMD, ARGS))
    data = json.loads(added)
    assert data["theme"] == "dark" and data["mcpServers"]["other"] == {"command": "x"}
    assert data["mcpServers"]["tax-law"] == {"command": "wsl", "args": ARGS}
    assert setup.update_json(added, "mcpServers", setup.entry("mcpServers", CMD, ARGS)) == added   # idempotent
    removed = json.loads(setup.update_json(added, "mcpServers", None))
    assert removed == {"theme": "dark", "mcpServers": {"other": {"command": "x"}}}
    vscode = json.loads(setup.update_json("", "servers", setup.entry("servers", CMD, ARGS)))
    assert vscode == {"servers": {"tax-law": {"type": "stdio", "command": "wsl", "args": ARGS}}}


def test_toml_merge_replaces_only_our_table():
    old = ('model = "o4"\n\n[mcp_servers.tax-law]\ncommand = "old"\nargs = []\n[mcp_servers.tax-law.env]\nA = "1"\n\n'
           '[mcp_servers.other]\ncommand = "y"\n')
    new = setup.update_toml(old, CMD, ARGS)
    assert new.startswith('model = "o4"\n') and '[mcp_servers.other]\ncommand = "y"\n' in new
    assert new.count("[mcp_servers.tax-law]") == 1 and 'command = "old"' not in new and "A = " not in new
    assert 'command = "wsl"' in new and json.dumps(ARGS) in new
    assert setup.update_toml(new, CMD, ARGS) == new
    assert "tax-law" not in setup.update_toml(new, None, None)
    assert setup.update_toml("", CMD, ARGS).startswith("[mcp_servers.tax-law]\n")


def make_clients(tmp_path):
    (tmp_path / ".cursor").mkdir()
    (tmp_path / ".gemini").mkdir()
    (tmp_path / ".gemini" / "settings.json").write_text('{"theme": "x", // comment\n}', encoding="utf-8")
    (tmp_path / "AppData" / "Code" / "User").mkdir(parents=True)
    return setup.clients(tmp_path, "Windows", tmp_path / "AppData")


def test_only_installed_tools_are_touched_and_commented_files_are_skipped(tmp_path):
    found = {c["name"]: setup.plan(c, CMD, ARGS, remove=False) for c in make_clients(tmp_path)}
    assert found["Cursor"][0] == "create" and found["VS Code (GitHub Copilot)"][0] == "create"
    assert found["Gemini CLI"][0].startswith("skipped") and found["Gemini CLI"][1] is None
    assert found["Codex"] == ("not installed", None) and found["Claude Desktop"] == ("not installed", None)


def test_preview_writes_nothing_and_apply_backs_up(tmp_path, monkeypatch, capsys):
    make_clients(tmp_path)
    (tmp_path / ".cursor" / "mcp.json").write_text('{"mcpServers": {"other": {"command": "x"}}}', encoding="utf-8")
    monkeypatch.setattr(setup, "in_wsl", lambda: False)
    monkeypatch.setattr(setup.Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr(setup.platform, "system", lambda: "Linux")
    assert setup.main([]) == 0
    assert json.loads((tmp_path / ".cursor" / "mcp.json").read_text()) == {"mcpServers": {"other": {"command": "x"}}}
    assert setup.main(["--apply"]) == 0
    written = json.loads((tmp_path / ".cursor" / "mcp.json").read_text())
    assert written["mcpServers"]["tax-law"]["command"] == "bash" and "other" in written["mcpServers"]
    assert len(list((tmp_path / ".cursor").glob("mcp.json.bak-*"))) == 1
    assert setup.main(["--remove", "--apply"]) == 0
    assert json.loads((tmp_path / ".cursor" / "mcp.json").read_text()) == {"mcpServers": {"other": {"command": "x"}}}
    assert "claude mcp remove -s user tax-law" in capsys.readouterr().out


@pytest.mark.parametrize("windows", [True, False])
def test_claude_code_command_quotes_a_path_with_spaces(windows):
    command, args = setup.server_command(windows)
    line = setup.claude_code_command(command, [*args[:-1], "/mnt/c/Users/A B/ops/mcp-stdio.sh"], remove=False)
    assert line.startswith("claude mcp add -s user tax-law -- ") and line.endswith('"/mnt/c/Users/A B/ops/mcp-stdio.sh"')
