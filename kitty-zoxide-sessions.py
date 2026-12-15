#!/usr/bin/env python3
from __future__ import annotations

import argparse
import atexit
import logging
import os
import re
import shlex
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

LOGGER = logging.getLogger("kitty-zoxide-sessions")
ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;]*m")


def close_launcher_window(window_id: str | None) -> None:
    if not window_id:
        return
    subprocess.run(
        ["kitty", "@", "close-window", "--match", f"id:{window_id}"],
        check=False,
    )


def setup_logging(log_dir: Path) -> None:
    if LOGGER.handlers:
        return

    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / "kitty-zoxide-sessions.log"

    handler = logging.FileHandler(log_path, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    LOGGER.addHandler(handler)
    LOGGER.setLevel(logging.DEBUG)
    LOGGER.propagate = False


def emit(message: str, *, stderr: bool = False) -> None:
    stream = sys.stderr if stderr else sys.stdout
    print(message, file=stream)
    if stderr:
        LOGGER.error(message)
    else:
        LOGGER.info(message)


def strip_ansi(text: str) -> str:
    return ANSI_ESCAPE_RE.sub("", text)


def log(message: str, enabled: bool) -> None:
    if enabled:
        LOGGER.debug(message)


def resolve_session_dir() -> Path:
    data_home = os.environ.get("XDG_DATA_HOME")
    base_dir = Path(data_home) if data_home else Path.home() / ".local" / "share"
    return base_dir / "kitty-sessions"


def resolve_templates_dir() -> Path:
    config_home = os.environ.get("XDG_CONFIG_HOME")
    base_dir = Path(config_home) if config_home else Path.home() / ".config"
    return base_dir / "kitty" / "templates"


def select_item(
    candidates: str,
    prompt: str,
    *,
    ansi: bool,
    extra_args: list[str] | None = None,
) -> tuple[str, int]:
    try:
        fzf_command = ["fzf", "--reverse", "--no-sort", "--prompt", prompt]
        if ansi:
            fzf_command.insert(1, "--ansi")
        if extra_args:
            fzf_command.extend(extra_args)
        proc = subprocess.run(
            fzf_command,
            input=candidates,
            stdout=subprocess.PIPE,
            text=True,
        )
    except FileNotFoundError:
        emit("kitty-zoxide-sessions: fzf command not found", stderr=True)
        return "", 1

    if proc.returncode != 0:
        return "", 2

    return proc.stdout.strip(), 0


def list_session_files(session_dir: Path) -> list[Path]:
    if not session_dir.exists():
        return []
    return sorted(session_dir.glob("*.kitty-session"))


def discover_templates(templates_dir: Path) -> list[Path]:
    templates: list[Path] = []
    seen_stems: set[str] = set()

    if templates_dir.is_dir():
        for path in sorted(templates_dir.glob("*.kitty-session")):
            templates.append(path)
            seen_stems.add(path.stem)

    default_template = Path(__file__).resolve().with_name("default.kitty-session")
    if default_template.is_file() and default_template.stem not in seen_stems:
        templates.append(default_template)

    return templates


def launch_kitty_session(session_file: Path) -> int:
    try:
        result = subprocess.run(
            ["kitten", "@", "action", "goto_session", str(session_file)],
            check=False,
        )
    except FileNotFoundError:
        emit("kitty-zoxide-sessions: kitten command not found", stderr=True)
        return 1

    return result.returncode


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="kitty-zoxide-sessions",
        description="Manage and launch kitty sessions from zoxide entries.",
        epilog=(
            "For more information about kitty sessions visit: "
            "https://sw.kovidgoyal.net/kitty/sessions/"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "-d", "--debug", action="store_true", help="Enable debug logging"
    )
    parser.add_argument(
        "-n",
        "--new",
        action="store_true",
        help="Create a new session from zoxide folders",
    )
    parser.add_argument(
        "-e", "--edit", action="store_true", help="Edit a saved session file"
    )
    parser.add_argument(
        "-D", "--delete", action="store_true", help="Delete a saved session file"
    )
    parser.add_argument(
        "--delete-all", action="store_true", help="Delete all saved session files"
    )
    parser.add_argument(
        "--ansi", action="store_true", help="Enable ANSI formatting in fzf"
    )
    parser.add_argument(
        "-c",
        "--auto-close",
        action="store_true",
        help="Close launcher window on exit",
    )
    parser.add_argument(
        "-t",
        "--template",
        help="Skip template picker and use a specific kitty session template",
    )
    return parser


def parse_args(
    parser: argparse.ArgumentParser, argv: list[str]
) -> argparse.Namespace | int:
    try:
        return parser.parse_args(argv[1:])
    except SystemExit:
        return 1


@dataclass(frozen=True)
class AppContext:
    session_dir: Path
    templates_dir: Path
    parser: argparse.ArgumentParser
    debug: bool
    ansi: bool
    template_path: Path | None
    launcher_window_id: str | None


class Operation:
    def __init__(self, context: AppContext) -> None:
        self.context = context

    def run(self) -> int:
        raise NotImplementedError


class DeleteAllSessions(Operation):
    def confirm_delete_all(self) -> bool:
        emit("This will delete all kitty session files.")
        try:
            response = input("Type 'yes' to continue: ").strip().lower()
        except EOFError:
            return False
        return response == "yes"

    def run(self) -> int:
        session_files = list_session_files(self.context.session_dir)
        if not session_files:
            emit("kitty-zoxide-sessions: no session files to delete", stderr=True)
            return 1

        if not self.confirm_delete_all():
            emit("Delete all cancelled", stderr=True)
            return 1

        failed = False
        for session_file in session_files:
            try:
                session_file.unlink()
            except OSError as exc:
                emit(
                    f"kitty-zoxide-sessions: failed to delete session file '{session_file}' ({exc})",
                    stderr=True,
                )
                failed = True

        if failed:
            return 1

        msg = "Deleted all session files"
        emit(msg)
        log(msg, self.context.debug)
        return 0


class ExistingSessionOperation(Operation):
    prompt_label = "session > "

    def handle_session(self, session_file: Path) -> int:
        raise NotImplementedError

    def run(self) -> int:
        session_files = list_session_files(self.context.session_dir)
        if not session_files:
            emit(
                "kitty-zoxide-sessions: no saved sessions found (use --new to create one)",
                stderr=True,
            )
            return 1

        candidates = "\n".join(path.stem for path in session_files)
        selection, selection_status = select_item(
            candidates,
            self.prompt_label,
            ansi=self.context.ansi,
        )
        if selection_status != 0:
            return selection_status

        session_name = strip_ansi(selection)
        if not session_name:
            emit("No session selected", stderr=True)
            return 1

        session_file = self.context.session_dir / f"{session_name}.kitty-session"
        if not session_file.exists():
            emit(
                f"kitty-zoxide-sessions: session file not found: {session_file}",
                stderr=True,
            )
            return 1

        log(f"Selected existing session: {session_file}", self.context.debug)
        return self.handle_session(session_file)


class LaunchSession(ExistingSessionOperation):
    prompt_label = "open session > "

    def handle_session(self, session_file: Path) -> int:
        return launch_kitty_session(session_file)


class EditSession(ExistingSessionOperation):
    prompt_label = "edit session > "

    def handle_session(self, session_file: Path) -> int:
        default_editor = "nvim"
        editor = os.environ.get("EDITOR", default_editor)
        editor_parts = shlex.split(editor) if editor else [default_editor]
        editor_parts.append(str(session_file))
        try:
            result = subprocess.run(editor_parts)
            return result.returncode
        except FileNotFoundError:
            emit(
                f"kitty-zoxide-sessions: editor '{editor_parts[0]}' not found",
                stderr=True,
            )
            return 1


class DeleteSession(ExistingSessionOperation):
    prompt_label = "delete session > "

    def handle_session(self, session_file: Path) -> int:
        try:
            session_file.unlink()
        except OSError as exc:
            emit(
                f"kitty-zoxide-sessions: failed to delete session file '{session_file}' ({exc})",
                stderr=True,
            )
            return 1

        emit(f"Deleted session: {session_file.stem}")
        log(f"Deleted session file: {session_file}", self.context.debug)
        return 0


class CreateSession(Operation):
    def run_zoxide(self) -> list[str] | None:
        try:
            result = subprocess.run(
                ["zoxide", "query", "-l"],
                check=True,
                stdout=subprocess.PIPE,
                text=True,
            )
        except FileNotFoundError:
            emit("kitty-zoxide-sessions: zoxide command not found", stderr=True)
            return None
        except subprocess.CalledProcessError as exc:
            emit(
                f"kitty-zoxide-sessions: failed to query zoxide (exit code {exc.returncode})",
                stderr=True,
            )
            return None

        return [line for line in result.stdout.splitlines() if line]

    def choose_template(self) -> tuple[Path | None, int]:
        if self.context.template_path is not None:
            return self.context.template_path, 0

        templates = discover_templates(self.context.templates_dir)
        if not templates:
            emit(
                f"kitty-zoxide-sessions: no templates found in '{self.context.templates_dir}'",
                stderr=True,
            )
            return None, 1

        candidates = "\n".join(f"{path.stem}\t{path}" for path in templates)
        selection, status = select_item(
            candidates,
            "template > ",
            ansi=self.context.ansi,
            extra_args=[
                "--delimiter=\t",
                "--with-nth=1",
                "--preview=cat {2}",
                "--preview-window=right:55%",
            ],
        )
        if status != 0:
            return None, status

        parts = strip_ansi(selection).split("\t", 1)
        if len(parts) != 2 or not parts[1]:
            emit("No template selected", stderr=True)
            return None, 1

        return Path(parts[1]), 0

    def run(self) -> int:
        zoxide_paths = self.run_zoxide()
        if zoxide_paths is None:
            return 1
        if not zoxide_paths:
            emit("kitty-zoxide-sessions: no zoxide directories found", stderr=True)
            return 1

        selection, folder_status = select_item(
            "\n".join(zoxide_paths),
            "new session folder > ",
            ansi=self.context.ansi,
        )
        if folder_status != 0:
            return folder_status

        session_path = strip_ansi(selection)
        if not session_path:
            emit("No folder selected", stderr=True)
            return 1

        chosen_template, template_status = self.choose_template()
        if template_status != 0 or chosen_template is None:
            return template_status

        try:
            raw_template = chosen_template.read_text(encoding="utf-8")
        except OSError as exc:
            emit(
                f"kitty-zoxide-sessions: failed to read template '{chosen_template}' ({exc})",
                stderr=True,
            )
            return 1

        try:
            self.context.session_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            emit(
                f"kitty-zoxide-sessions: failed to create session directory ({exc})",
                stderr=True,
            )
            return 1

        session_name = Path(session_path).name
        session_file = self.context.session_dir / f"{session_name}.kitty-session"
        rendered = raw_template.replace("@@session-path@@", session_path).replace(
            "@@session@@", session_name
        )

        try:
            session_file.write_text(rendered, encoding="utf-8")
        except OSError as exc:
            emit(
                f"kitty-zoxide-sessions: failed to write session file ({exc})",
                stderr=True,
            )
            return 1

        log(
            f"Created session '{session_file}' from template '{chosen_template}' for '{session_path}'",
            self.context.debug,
        )
        return launch_kitty_session(session_file)


def main(argv: list[str]) -> int:
    session_dir = resolve_session_dir()
    templates_dir = resolve_templates_dir()
    setup_logging(session_dir)

    parser = build_parser()
    parsed = parse_args(parser, argv)
    if isinstance(parsed, int):
        return parsed

    mode_count = sum([parsed.new, parsed.edit, parsed.delete, parsed.delete_all])
    if mode_count > 1:
        emit(
            "kitty-zoxide-sessions: --new, --edit, --delete, and --delete-all are mutually exclusive",
            stderr=True,
        )
        return 1

    if parsed.auto_close:
        atexit.register(close_launcher_window, os.environ.get("KITTY_WINDOW_ID"))

    template_path = Path(parsed.template).expanduser() if parsed.template else None
    context = AppContext(
        session_dir=session_dir,
        templates_dir=templates_dir,
        parser=parser,
        debug=parsed.debug,
        ansi=parsed.ansi,
        template_path=template_path,
        launcher_window_id=os.environ.get("KITTY_WINDOW_ID"),
    )

    if parsed.delete_all:
        op: Operation = DeleteAllSessions(context)
    elif parsed.delete:
        op = DeleteSession(context)
    elif parsed.edit:
        op = EditSession(context)
    elif parsed.new:
        op = CreateSession(context)
    else:
        op = LaunchSession(context)

    return op.run()


if __name__ == "__main__":
    sys.exit(main(sys.argv))
