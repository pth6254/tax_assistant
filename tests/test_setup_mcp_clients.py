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


def test_opencode_uses_its_nested_local_command_format():
    new = json.loads(setup.update_json("", "opencode", setup.entry("opencode", CMD, ARGS)))
    assert new == {"$schema": "https://opencode.ai/config.json",
                   "mcp": {"servers": {"tax-law": {"type": "local", "command": ["wsl", *ARGS]}}}}
    old = json.dumps({"model": "x", "mcp": {"servers": {"other": {"type": "remote", "url": "u"}}}})
    kept = json.loads(setup.update_json(old, "opencode", setup.entry("opencode", CMD, ARGS)))
    assert kept["model"] == "x" and set(kept["mcp"]["servers"]) == {"other", "tax-law"} and "$schema" not in kept
    assert json.loads(setup.update_json(json.dumps(kept), "opencode", None))["mcp"]["servers"] == {
        "other": {"type": "remote", "url": "u"}}


def test_editor_extensions_and_cli_agents_are_found_where_they_keep_settings(tmp_path):
    storage = tmp_path / "AppData" / "Code" / "User" / "globalStorage"
    for folder in ["saoudrizwan.claude-dev", "rooveterinaryinc.roo-cline"]:
        (storage / folder).mkdir(parents=True)
    for folder in [".config/opencode", ".qwen", ".kiro", ".codex"]:
        (tmp_path / folder).mkdir(parents=True)
    (tmp_path / ".config" / "opencode" / "opencode.jsonc").write_text("{}", encoding="utf-8")
    found = {c["name"]: c for c in setup.clients(tmp_path, "Windows", tmp_path / "AppData")}
    assert found["Cline (VS Code)"]["path"].name == "cline_mcp_settings.json"
    assert found["Roo Code (VS Code)"]["path"].name == "mcp_settings.json"
    assert found["OpenCode"]["path"].name == "opencode.jsonc"          # an existing .jsonc is used, not shadowed
    assert found["Kiro"]["path"] == tmp_path / ".kiro" / "settings" / "mcp.json"
    statuses = {name: setup.plan(c, CMD, ARGS, remove=False)[0] for name, c in found.items()}
    for name in ["Cline (VS Code)", "Roo Code (VS Code)", "OpenCode", "Qwen Code", "Kiro", "Codex"]:
        assert statuses[name] in {"create", "update"}, name


def test_hermes_gets_its_own_add_command_with_args_last():
    line = setup.hermes_command(CMD, ARGS, remove=False)
    assert line.startswith("hermes mcp add tax-law --command wsl --args -e bash ")
    assert line.endswith(setup._quoted([ARGS[-1]]))


def test_from_wsl_both_windows_apps_and_wsl_tools_are_set_up(tmp_path, monkeypatch, capsys):
    win, linux = tmp_path / "win", tmp_path / "linux"
    (win / ".codex").mkdir(parents=True)
    (linux / ".codex").mkdir(parents=True)
    monkeypatch.setattr(setup, "in_wsl", lambda: True)
    monkeypatch.setattr(setup, "windows_dir", lambda name: win if name == "USERPROFILE" else win / "AppData")
    monkeypatch.setattr(setup.Path, "home", classmethod(lambda cls: linux))
    assert setup.main(["--apply"]) == 0
    assert 'command = "wsl"' in (win / ".codex" / "config.toml").read_text()
    assert 'command = "bash"' in (linux / ".codex" / "config.toml").read_text()
    out = capsys.readouterr().out
    assert "[Windows]" in out and "[WSL]" in out
    assert setup.main(["--here", "--remove", "--apply"]) == 0
    assert "tax-law" in (win / ".codex" / "config.toml").read_text()
    assert "tax-law" not in (linux / ".codex" / "config.toml").read_text()
