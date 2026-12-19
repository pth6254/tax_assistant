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


GOOSE = """# my goose
GOOSE_PROVIDER: openai
extensions:
  developer:
    enabled: true
    type: builtin
  tax-law:
    type: stdio
    cmd: old
GOOSE_MODEL: gpt
"""


def test_goose_yaml_replaces_only_our_extension_and_keeps_comments():
    block = setup.yaml_block("goose", CMD, ARGS)
    new = setup.update_yaml(GOOSE, "goose", block)
    assert new.startswith("# my goose\nGOOSE_PROVIDER: openai\nextensions:\n")
    assert "  developer:\n    enabled: true\n    type: builtin\n" in new and new.endswith("GOOSE_MODEL: gpt\n")
    assert "cmd: old" not in new and new.count("  tax-law:") == 1 and '    cmd: "wsl"' in new
    assert setup.update_yaml(new, "goose", block) == new
    removed = setup.update_yaml(new, "goose", None)
    assert "tax-law" not in removed and "  developer:" in removed and removed.endswith("GOOSE_MODEL: gpt\n")
    only_ours = setup.update_yaml("extensions:\n" + "\n".join(block) + "\n", "goose", None)
    assert only_ours == "extensions: {}\n"
    assert setup.update_yaml("GOOSE_MODEL: x\n", "goose", block).startswith("GOOSE_MODEL: x\nextensions:\n  tax-law:")
    assert setup.update_yaml("extensions: {}\n", "goose", block).startswith("extensions:\n  tax-law:")


def test_continue_yaml_list_entry_and_unusual_layouts_are_left_alone():
    text = "name: Local\nversion: 1.0.0\nschema: v1\nmodels:\n  - name: m\nmcpServers:\n  - name: other\n    command: x\n"
    new = setup.update_yaml(text, "continue", setup.yaml_block("continue", CMD, ARGS))
    assert "  - name: tax-law\n    type: stdio\n" in new and "  - name: other\n    command: x\n" in new
    assert new.startswith("name: Local\nversion: 1.0.0\nschema: v1\nmodels:\n  - name: m\n")
    assert setup.update_yaml(new, "continue", None) == text
    with pytest.raises(ValueError):
        setup.update_yaml("mcpServers:\n- name: other\n  command: x\n", "continue", setup.yaml_block("continue", CMD, ARGS))


def test_copilot_cli_zed_and_junie_formats(tmp_path):
    assert setup.entry("copilot", CMD, ARGS) == {"type": "local", "command": "wsl", "args": ARGS, "env": {}, "tools": ["*"]}
    zed = json.loads(setup.update_json('{"theme": "One Dark"}', "zed", setup.entry("zed", CMD, ARGS)))
    assert zed == {"theme": "One Dark", "context_servers": {"tax-law": {"command": "wsl", "args": ARGS, "env": {}}}}
    for folder in [".copilot", ".junie", ".continue", "AppData/Zed", "AppData/Block/goose/config"]:
        (tmp_path / folder).mkdir(parents=True)
    (tmp_path / "AppData" / "Zed" / "settings.json").write_text('// Zed settings\n{"theme": "x"}', encoding="utf-8")
    found = {c["name"]: c for c in setup.clients(tmp_path, "Windows", tmp_path / "AppData")}
    statuses = {name: setup.plan(c, CMD, ARGS, remove=False)[0] for name, c in found.items()}
    assert statuses["GitHub Copilot CLI"] == "create" and statuses["Junie (JetBrains)"] == "create"
    assert statuses["Goose"] == "create"
    assert found["Goose"]["path"] == tmp_path / "AppData" / "Block" / "goose" / "config" / "config.yaml"
    assert statuses["Zed"].startswith("skipped") and "Add Local Server" in statuses["Zed"]     # comments: not rewritten
    assert statuses["Continue"].startswith("skipped") and "config.yaml" in statuses["Continue"]  # never invented


def test_ui_only_apps_get_values_to_paste(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(setup, "in_wsl", lambda: False)
    monkeypatch.setattr(setup.Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr(setup.platform, "system", lambda: "Linux")
    setup.main([])
    out = capsys.readouterr().out
    assert "JetBrains AI Assistant" in out and "Cherry Studio" in out and "Unsloth Studio" in out
    pasted = out.split("붙여 넣을 값:\n    ")[1].splitlines()[0]
    assert json.loads(pasted) == {"mcpServers": {"tax-law": {"command": "bash", "args": [ARGS[-1]]}}}
