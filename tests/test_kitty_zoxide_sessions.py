import importlib.util
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

MODULE_PATH = Path(__file__).resolve().parents[1] / "kitty-zoxide-sessions.py"


@pytest.fixture
def module():
    name = f"kitty_zoxide_sessions_{uuid.uuid4().hex}"
    spec = importlib.util.spec_from_file_location(name, MODULE_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError("Failed to load module spec")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def build_context(
    module,
    session_dir,
    templates_dir=None,
    template_path=None,
    ansi=False,
):
    return module.AppContext(
        session_dir=session_dir,
        templates_dir=templates_dir or (session_dir / "templates"),
        parser=module.build_parser(),
        debug=False,
        ansi=ansi,
        template_path=template_path,
        launcher_window_id=None,
    )


def test_close_launcher_window_noop(module, monkeypatch):
    called = []

    def fake_run(*_args, **_kwargs):
        called.append(True)
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(module.subprocess, "run", fake_run)
    module.close_launcher_window(None)
    assert called == []


def test_close_launcher_window_executes(module, monkeypatch):
    calls = []

    def fake_run(args, check=False):
        calls.append((args, check))
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(module.subprocess, "run", fake_run)
    module.close_launcher_window("123")
    assert calls == [(["kitty", "@", "close-window", "--match", "id:123"], False)]


def test_resolve_session_dir_uses_xdg_data_home(module, monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    assert module.resolve_session_dir() == tmp_path / "kitty-sessions"


def test_resolve_templates_dir_uses_xdg_config_home(module, monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert module.resolve_templates_dir() == tmp_path / "kitty" / "templates"


def test_list_session_files_sorted(module, tmp_path):
    (tmp_path / "b.kitty-session").write_text("", encoding="utf-8")
    (tmp_path / "a.kitty-session").write_text("", encoding="utf-8")
    (tmp_path / "notes.txt").write_text("", encoding="utf-8")
    files = module.list_session_files(tmp_path)
    assert [path.name for path in files] == ["a.kitty-session", "b.kitty-session"]


def test_discover_templates_finds_custom_and_default(module, tmp_path):
    templates_dir = tmp_path / "templates"
    templates_dir.mkdir()
    custom = templates_dir / "python-dev.kitty-session"
    custom.write_text("new_tab Code", encoding="utf-8")

    templates = module.discover_templates(templates_dir)
    stems = [t.stem for t in templates]
    assert "python-dev" in stems
    assert "default" in stems


def test_strip_ansi(module):
    assert module.strip_ansi("\x1b[1m[session]\x1b[0m demo") == "[session] demo"


def test_parse_args_invalid_returns_one(module):
    parser = module.build_parser()
    result = module.parse_args(parser, ["prog", "--nope"])
    assert result == 1


def test_select_item_fzf_missing(module, monkeypatch, capsys):
    def fake_run(*_args, **_kwargs):
        raise FileNotFoundError

    monkeypatch.setattr(module.subprocess, "run", fake_run)
    selection, code = module.select_item("a", "prompt> ", ansi=False)
    assert selection == ""
    assert code == 1
    assert "fzf command not found" in capsys.readouterr().err


def test_select_item_nonzero_return(module, monkeypatch):
    def fake_run(*_args, **_kwargs):
        return SimpleNamespace(returncode=2, stdout="choice")

    monkeypatch.setattr(module.subprocess, "run", fake_run)
    selection, code = module.select_item("a", "prompt> ", ansi=True)
    assert selection == ""
    assert code == 2


def test_select_item_with_ansi_passes_flag(module, monkeypatch):
    calls = []

    def fake_run(args, **_kwargs):
        calls.append(args)
        return SimpleNamespace(returncode=0, stdout="picked")

    monkeypatch.setattr(module.subprocess, "run", fake_run)
    selection, code = module.select_item("a", "prompt> ", ansi=True)
    assert selection == "picked"
    assert code == 0
    assert "--ansi" in calls[0]


def test_launch_session_lists_only_saved_sessions(module, monkeypatch, tmp_path):
    (tmp_path / "b.kitty-session").write_text("data", encoding="utf-8")
    target = tmp_path / "a.kitty-session"
    target.write_text("data", encoding="utf-8")
    context = build_context(module, tmp_path, ansi=True)

    seen = {}
    launched = []

    def fake_select_item(candidates, prompt, *, ansi, extra_args=None):
        seen["candidates"] = candidates
        seen["prompt"] = prompt
        seen["ansi"] = ansi
        return "a", 0

    monkeypatch.setattr(module, "select_item", fake_select_item)
    monkeypatch.setattr(
        module, "launch_kitty_session", lambda path: launched.append(path) or 0
    )

    assert module.LaunchSession(context).run() == 0
    assert seen["candidates"] == "a\nb"
    assert seen["prompt"] == "open session > "
    assert seen["ansi"] is True
    assert launched == [target]


def test_launch_session_no_saved_sessions(module, tmp_path, capsys):
    context = build_context(module, tmp_path)
    assert module.LaunchSession(context).run() == 1
    assert "no saved sessions found" in capsys.readouterr().err


def test_delete_session_deletes_file(module, monkeypatch, tmp_path):
    session_file = tmp_path / "demo.kitty-session"
    session_file.write_text("data", encoding="utf-8")
    context = build_context(module, tmp_path)

    monkeypatch.setattr(module, "select_item", lambda *_a, **_kw: ("demo", 0))
    assert module.DeleteSession(context).run() == 0
    assert not session_file.exists()


def test_delete_all_sessions_cancel(module, monkeypatch, tmp_path):
    session_file = tmp_path / "demo.kitty-session"
    session_file.write_text("data", encoding="utf-8")
    context = build_context(module, tmp_path)
    op = module.DeleteAllSessions(context)

    monkeypatch.setattr(op, "confirm_delete_all", lambda: False)
    assert op.run() == 1
    assert session_file.exists()


def test_edit_session_uses_env_editor(module, monkeypatch, tmp_path):
    session_file = tmp_path / "demo.kitty-session"
    session_file.write_text("data", encoding="utf-8")
    context = build_context(module, tmp_path)
    calls = []

    monkeypatch.setattr(module, "select_item", lambda *_a, **_kw: ("demo", 0))

    def fake_run(args):
        calls.append(args)
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(module.subprocess, "run", fake_run)
    monkeypatch.setenv("EDITOR", "vim -p")

    assert module.EditSession(context).run() == 0
    assert calls == [["vim", "-p", str(session_file)]]


def test_edit_session_missing_binary(module, monkeypatch, tmp_path, capsys):
    session_file = tmp_path / "demo.kitty-session"
    session_file.write_text("data", encoding="utf-8")
    context = build_context(module, tmp_path)

    monkeypatch.setattr(module, "select_item", lambda *_a, **_kw: ("demo", 0))

    def fake_run(_args):
        raise FileNotFoundError

    monkeypatch.setattr(module.subprocess, "run", fake_run)
    monkeypatch.setenv("EDITOR", "missing-editor")

    assert module.EditSession(context).run() == 1
    assert "editor 'missing-editor' not found" in capsys.readouterr().err


def test_launch_kitty_session_missing_kitten(module, monkeypatch, tmp_path, capsys):
    def fake_run(*_args, **_kwargs):
        raise FileNotFoundError

    monkeypatch.setattr(module.subprocess, "run", fake_run)
    session_file = tmp_path / "demo.kitty-session"
    assert module.launch_kitty_session(session_file) == 1
    assert "kitten command not found" in capsys.readouterr().err


def test_create_session_prompts_folder_and_template(module, monkeypatch, tmp_path):
    templates_dir = tmp_path / "templates"
    templates_dir.mkdir()
    custom_tpl = templates_dir / "fullstack.kitty-session"
    custom_tpl.write_text("path=@@session-path@@ name=@@session@@", encoding="utf-8")

    context = build_context(module, tmp_path, templates_dir=templates_dir)
    zoxide_path = str(tmp_path / "smart-grid")
    monkeypatch.setattr(module.CreateSession, "run_zoxide", lambda _self: [zoxide_path])

    prompts = []
    launched = []

    def fake_select_item(candidates, prompt, *, ansi, extra_args=None):
        prompts.append(prompt)
        if prompt == "new session folder > ":
            assert candidates == zoxide_path
            return zoxide_path, 0
        assert prompt == "template > "
        assert f"fullstack\t{custom_tpl}" in candidates
        return f"fullstack\t{custom_tpl}", 0

    monkeypatch.setattr(module, "select_item", fake_select_item)
    monkeypatch.setattr(
        module, "launch_kitty_session", lambda path: launched.append(path) or 0
    )

    assert module.CreateSession(context).run() == 0
    created_file = tmp_path / "smart-grid.kitty-session"
    assert (
        created_file.read_text(encoding="utf-8")
        == f"path={zoxide_path} name=smart-grid"
    )
    assert prompts == ["new session folder > ", "template > "]
    assert launched == [created_file]


def test_create_session_explicit_template_skips_picker(module, monkeypatch, tmp_path):
    explicit_tpl = tmp_path / "explicit.kitty-session"
    explicit_tpl.write_text("cd @@session-path@@", encoding="utf-8")

    context = build_context(module, tmp_path, template_path=explicit_tpl)
    zoxide_path = str(tmp_path / "proj")
    monkeypatch.setattr(module.CreateSession, "run_zoxide", lambda _self: [zoxide_path])

    def fake_select_item(_candidates, prompt, *, ansi, extra_args=None):
        assert prompt == "new session folder > "
        return zoxide_path, 0

    monkeypatch.setattr(module, "select_item", fake_select_item)
    monkeypatch.setattr(module, "launch_kitty_session", lambda _path: 0)

    assert module.CreateSession(context).run() == 0
    assert (tmp_path / "proj.kitty-session").read_text(
        encoding="utf-8"
    ) == f"cd {zoxide_path}"


def test_run_zoxide_missing_binary(module, monkeypatch, tmp_path, capsys):
    context = build_context(module, tmp_path)
    op = module.CreateSession(context)

    def fake_run(*_args, **_kwargs):
        raise FileNotFoundError

    monkeypatch.setattr(module.subprocess, "run", fake_run)
    assert op.run_zoxide() is None
    assert "zoxide command not found" in capsys.readouterr().err


def test_main_rejects_mutually_exclusive_flags(module, capsys):
    assert module.main(["prog", "--new", "--edit"]) == 1
    assert "mutually exclusive" in capsys.readouterr().err
