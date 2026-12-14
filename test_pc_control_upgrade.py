"""Offline structural and local file-operation tests for NICO PC tools.

Windows-only APIs are intentionally mocked; run the actual app on Windows for
hardware/UI integration testing after installation.
"""
from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SANDBOX = Path(tempfile.mkdtemp(prefix="nico_pc_control_test_"))
WORKSPACE = SANDBOX / "workspace"
WORKSPACE.mkdir()

# Minimal dependency fakes let us test imports and portable behaviour on any OS.
config = types.ModuleType("config")
config.BASE_DIR = WORKSPACE / "NICO"
config.BASE_DIR.mkdir()
config.WORKSPACE_ROOTS = [WORKSPACE, config.BASE_DIR]
config.GROQ_API_KEY = ""
config.GROQ_CHAT_URL = "https://example.invalid"
sys.modules["config"] = config

actions = types.ModuleType("actions")
actions.NO_WINDOW = 0
actions.log = lambda _message: None
actions._launch = lambda _target: None
sys.modules["actions"] = actions

netstate = types.ModuleType("netstate")
netstate.force_offline = True
sys.modules["netstate"] = netstate

safety = types.ModuleType("safety")
class ToolError(Exception):
    pass
safety.ToolError = ToolError
safety.resolve_path = lambda value: Path(value).expanduser().resolve()
safety.is_protected = lambda path: str(path).lower().startswith(("/windows", "/program files"))
safety.is_sensitive = lambda path: any(k in str(path).lower() for k in ("password", ".env", ".ssh", "token"))
safety.in_workspace = lambda path: any(
    Path(path).resolve() == root.resolve() or root.resolve() in Path(path).resolve().parents
    for root in config.WORKSPACE_ROOTS
)
safety.is_tainted = lambda: False
safety.has_pending_confirmation = lambda: False
PENDING = {"run": None}
def fake_ask_confirmation(summary, run, strict=False):
    PENDING["run"] = run
    return "PENDING_CONFIRMATION: " + summary
safety.ask_confirmation = fake_ask_confirmation
safety.mark_untrusted = lambda: None
safety.classify_command = lambda command: ("readonly", "") if command.strip().lower().startswith("get-date") else ("confirm", "")
sys.modules["safety"] = safety

winkeys = types.ModuleType("winkeys")
winkeys.require_windows = lambda: None
winkeys.foreground_title = lambda: "Test Window"
winkeys.combo = lambda *_keys: None
winkeys.vk_for = lambda key: ord(key[0].upper()) if key and len(key) == 1 else 0
winkeys.send_text = lambda _text: None
sys.modules["winkeys"] = winkeys

hud = types.ModuleType("hud")
hud.show = lambda query: f"showed {query}"
hud.hide = lambda: "hidden"
sys.modules["hud"] = hud


def load_module(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def assert_tool_contract(module):
    schema_names = [item["function"]["name"] for item in module.SCHEMAS]
    assert len(schema_names) == len(set(schema_names)), f"duplicate schema names in {module.__name__}"
    assert set(schema_names) == set(module.HANDLERS), f"schema/handler mismatch in {module.__name__}"
    for item in module.SCHEMAS:
        assert item["type"] == "function"
        params = item["function"]["parameters"]
        assert params["type"] == "object"
        assert isinstance(params.get("properties"), dict)
        assert set(params.get("required", [])) <= set(params["properties"])


def main():
    system = load_module("system_tools")
    control = load_module("control_tools")
    assert_tool_contract(system)
    assert_tool_contract(control)

    # Create/list/search/copy/move/rename: these are local file operations.
    new_dir = WORKSPACE / "created" / "nested"
    result = system.create_folder(str(new_dir))
    assert new_dir.is_dir() and "Created folder" in result

    note = new_dir / "nico_test_note.txt"
    result = system.create_file(str(note), "NICO local test content")
    assert note.read_text(encoding="utf-8") == "NICO local test content"
    assert "Saved" in result

    listing = system.list_files(str(new_dir))
    assert "nico_test_note.txt" in listing
    search = system.find_files("nico_test_note.txt", str(WORKSPACE))
    assert str(note) in search

    copy_target = WORKSPACE / "copy.txt"
    copied = system.copy_file(str(note), str(copy_target))
    assert copy_target.read_text(encoding="utf-8") == note.read_text(encoding="utf-8")
    assert "Copied" in copied

    moved_target = WORKSPACE / "moved.txt"
    moved = system.move_file(str(copy_target), str(moved_target))
    assert moved_target.exists() and not copy_target.exists()
    assert "Moved" in moved

    rename_prompt = system.rename_path(str(moved_target), "renamed.txt")
    assert rename_prompt.startswith("PENDING_CONFIRMATION:")
    renamed = PENDING["run"]()
    renamed_target = WORKSPACE / "renamed.txt"
    assert renamed_target.exists() and not moved_target.exists()
    assert "Renamed" in renamed

    # Overwrite, delete, script creation and command execution must queue
    # a confirmation rather than silently performing the action.
    confirmation = system.write_file(str(note), "replacement")
    assert confirmation.startswith("PENDING_CONFIRMATION:")
    delete_confirmation = system.delete_file(str(renamed_target))
    assert delete_confirmation.startswith("PENDING_CONFIRMATION:")
    command_confirmation = system.run_command("Get-Process | Stop-Process")
    assert command_confirmation.startswith("PENDING_CONFIRMATION:")

    assert "list_windows" in control.HANDLERS
    assert "get_active_window" in control.HANDLERS
    assert "minimize_window" in control.HANDLERS
    assert "maximize_window" in control.HANDLERS
    assert "restore_window" in control.HANDLERS
    assert "close_window" in control.HANDLERS
    assert "list_processes" in control.HANDLERS

    # Reproduce pc_tools._add_optional_tools' relevant collision policy:
    # system_tools may replace built-ins; control_tools adds only new names.
    merged_names = {
        "open_app", "open_website", "read_file", "write_file", "delete_file",
        "run_command", "open_folder", "list_folder", "close_app",
    }
    for module_name, module in (("system_tools", system), ("control_tools", control)):
        for schema in module.SCHEMAS:
            name = schema["function"]["name"]
            if name in merged_names:
                if module_name == "system_tools":
                    merged_names.remove(name)
                else:
                    continue
            merged_names.add(name)
    assert len(merged_names) == 9 + len(system.SCHEMAS) - 5 + len(control.SCHEMAS)
    assert "close_app" in system.HANDLERS
    required_new = {
        "create_file", "create_folder", "rename_path", "list_files", "find_files",
        "copy_file", "move_file", "get_active_window", "minimize_window",
        "maximize_window", "restore_window", "close_window", "list_processes",
    }
    assert required_new <= merged_names

    print(json.dumps({
        "result": "PASS",
        "system_tool_count": len(system.SCHEMAS),
        "control_tool_count": len(control.SCHEMAS),
        "merged_tool_name_count": len(merged_names),
        "pc_tools_optional_registration_simulation": "PASS",
        "portable_file_operations": ["create_folder", "create_file", "list_files", "find_files", "copy_file", "move_file", "rename_path"],
        "confirmation_checks": ["overwrite", "delete", "non_readonly_command"],
        "windows_apis": "mocked; requires a final test on the user's Windows PC",
    }, indent=2))


if __name__ == "__main__":
    main()
