"""Thin, portable JSON entry point. Native frameworks load only for desktop work."""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import traceback
from typing import Any, NoReturn

from ._version import __version__
from .config import SCHEMA_VERSION
from .parser import build_parser
from .models import PlanStepError


class UsageError(Exception):
    """Invalid CLI arguments reported by argparse."""


class _CLIParser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        # Let argparse format stderr for the parser that detected the error.
        try:
            super().error(message)
        except SystemExit as exc:
            raise UsageError(message) from exc


def command_schema(command_name: str | None = None) -> dict[str, Any]:
    parser = build_parser()
    sub = next(action for action in parser._actions if isinstance(action, argparse._SubParsersAction))
    commands = {}
    if command_name and command_name not in sub.choices:
        raise ValueError(f"Unknown command {command_name!r}")
    for name, command in sub.choices.items():
        if command_name and name != command_name:
            continue
        commands[name] = {
            "description": command.description or next((p.help for p in sub._choices_actions if p.dest == name), ""),
            "arguments": [
                {"name": a.dest, "flags": a.option_strings, "required": a.required,
                 "choices": list(a.choices) if a.choices is not None else None,
                 "nargs": a.nargs, "help": a.help}
                for a in command._actions if a.dest != "help"
            ],
        }
    return {"commands": commands, "global_flags": ["--compact", "--version"],
            "plan_schema": "https://github.com/ensomniac/codex-ui/blob/main/docs/plan.schema.json"}


def dispatch(args: argparse.Namespace) -> dict[str, Any]:
    if args.command == "capabilities":
        from .backends.registry import capabilities
        return capabilities()
    if args.command == "schema":
        return command_schema(args.command_name)
    if args.command == "upgrade":
        from .lifecycle import upgrade
        return upgrade(check=args.check)
    if args.command == "skill":
        from .skills import install
        return install(args.agent, args.path)
    if args.command == "run":
        from .plans import load_plan
        args.validated_plan = load_plan(args)
        if args.check:
            return {"valid": True, "action_count": len(args.validated_plan["actions"])}
    from .backends.registry import execute
    return execute(args)


def main(arguments: list[str] | None = None) -> int:
    started = time.perf_counter()
    if sys.platform == "win32":
        import subprocess
        from .windows_updates import active_python
        try:
            python = active_python()
            if python:
                argv = sys.argv[1:] if arguments is None else arguments
                return subprocess.call([str(python), "-I", "-m", "codex_ui", *argv])
        except (OSError, RuntimeError) as exc:
            print(json.dumps({"ok": False, "schema_version": SCHEMA_VERSION, "version": __version__,
                              "command": None, "error": {"type": type(exc).__name__, "message": str(exc)}}))
            return 1
    # Keep the global options and selected command even if a subparser fails.
    args = argparse.Namespace()
    try:
        build_parser(_CLIParser).parse_args(arguments, namespace=args)
    except UsageError as exc:
        error = {"type": type(exc).__name__, "message": str(exc)}
        _print_result(args, started, {"ok": False, "error": error})
        return 2

    output: dict[str, Any] = {"ok": True}
    try:
        output.update(dispatch(args))
    except Exception as exc:
        output.update(ok=False, error={"type": type(exc).__name__, "message": str(exc)})
        if isinstance(exc, PlanStepError):
            output["error"].update(step_index=exc.index, action=exc.kind,
                                   cause=type(exc.__cause__).__name__)
            output["completed_actions"] = exc.completed
        if os.environ.get("CODEX_UI_DEBUG"):
            output["error"]["traceback"] = traceback.format_exc()
    _print_result(args, started, output)
    return 0 if output["ok"] else 1


def _print_result(args: argparse.Namespace, started: float, result: dict[str, Any]) -> None:
    output = {"command": args.command, "version": __version__,
              "schema_version": SCHEMA_VERSION, **result}
    output["duration_ms"] = round((time.perf_counter() - started) * 1000, 1)
    print(json.dumps(output, indent=None if args.compact else 2, sort_keys=True))
