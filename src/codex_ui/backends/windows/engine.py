"""Dispatch public commands within one visible, coordinated desktop session."""
import argparse
from dataclasses import replace
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import time
import winreg

from PIL import ImageGrab
import win32api
import win32gui as gui

from ...conditions import wait_for
from ...plans import run_steps
from ...models import NoMatchError, Rect, ResolvedTarget, UIControlError
from ..common import (capture_pixel_to_screen, filter_windows, ocr_text_matches, point_from_args,
                      read_ocr, select_occurrence, target_from_args, target_from_mapping)
from . import accessibility as ax, desktop, input
from .capture import capture
from .session import Session


def resolve(spec, session):
    available = desktop.windows(include_hidden=True)
    if spec.chrome_url:
        from . import chrome
        return chrome.resolve(spec, available, session)
    if spec.window_id is not None:
        matches = [w for w in available if w.window_id == spec.window_id]
    elif spec.frontmost or not (spec.app or spec.title):
        matches = filter_windows([w for w in available if w.window_id == gui.GetForegroundWindow()],
                                 app=spec.app, title=spec.title)
    else:
        matches = filter_windows([w for w in available if w.on_screen], app=spec.app, title=spec.title)
    return ResolvedTarget(select_occurrence(matches, spec.occurrence, "window"))


def application_path(name):
    executable = {"google chrome": "chrome.exe", "microsoft edge": "msedge.exe"}.get(name.lower(), name)
    if Path(executable).is_file():
        return str(Path(executable).resolve())
    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            return winreg.QueryValue(root, r"Software\Microsoft\Windows\CurrentVersion\App Paths" + "\\" + executable)
        except OSError:
            pass
    executable = shutil.which(executable)
    if not executable:
        raise UIControlError(f"Cannot find application {name!r}")
    return executable


def tool_info(screens):
    diagnostics = {"input_desktop_available": desktop.input_desktop_available()}
    try:
        ax.client()[1].GetRootElement()
        diagnostics["accessibility_trusted"] = True
    except Exception as exc:
        diagnostics.update(accessibility_trusted=False, accessibility_error=str(exc))
    try:
        ImageGrab.grab(bbox=(0, 0, 1, 1), all_screens=True)
        win32api.GetCursorPos()
        diagnostics["screen_capture_available"] = True
    except Exception as exc:
        diagnostics.update(screen_capture_available=False, capture_error=str(exc))
    return {**diagnostics, "ok": bool(screens and diagnostics["input_desktop_available"] and diagnostics["accessibility_trusted"] and
                                      diagnostics["screen_capture_available"]),
            "platform": platform.platform(), "python": sys.executable, "launcher": shutil.which("codex-ui"),
            "tesseract": shutil.which("tesseract"), "displays": [s.to_json() for s in screens],
            "skill_path": str(Path.home() / ".codex/skills/control-local-ui")}


def activate(target, session):
    session.checkpoint()
    desktop.focus(target.window)
    session.window = target.window
    if target.chrome_tab:
        from . import chrome
        chrome.activate(target, session)
    target.window = replace(target.window, rect=desktop.window_rect(target.window.window_id))
    session.rect = target.window.rect
    session.checkpoint()


def press(args, target, session):
    name = args.name if args.command == "press" else args.text
    try:
        n = ax.match(ax.nodes(target.window.window_id), name, args.role, args.contains, args.element_occurrence)
    except NoMatchError:
        if args.command != "click-text":
            raise
        binary = shutil.which("tesseract")
        if not binary:
            raise UIControlError("No semantic control matched and Tesseract is unavailable")
        snap = capture(target.window.rect, target=target, label="text-ocr", image_format="png")
        words = ocr_text_matches(read_ocr(snap["path"], binary), name, args.contains)
        word = select_occurrence(words, args.element_occurrence, "OCR text")
        px, py = Rect(**word["pixel_rect"]).center
        session.checkpoint()
        screen_x, screen_y = capture_pixel_to_screen(snap, px, py)
        input.click((screen_x, screen_y))
        return {"method": "ocr", "match": word, "capture": snap, "screen_point": {"x": screen_x, "y": screen_y}}
    session.checkpoint()
    activation = n.activate()
    return {"method": "accessibility", "element": {**n.to_json(), "activation": activation}}


def action(args, target, session):
    session.checkpoint()
    cmd = args.command
    if cmd in ("press", "click-text"):
        return press(args, target, session)
    if cmd in ("click", "double-click", "move", "scroll"):
        if cmd == "scroll" and all(getattr(args, k, None) is None for k in ("at", "window_point", "normalized", "pixel", "capture")):
            point = target.window.rect.center
        else:
            point = point_from_args(args, target)
        if cmd == "move":
            input.glide(win32api.GetCursorPos(), point, getattr(args, "duration", .05), session.checkpoint)
        elif cmd == "scroll":
            input.scroll(point, int(args.delta_x), int(args.delta_y))
            return {"screen_point": point, "delta_x": args.delta_x, "delta_y": args.delta_y}
        else:
            input.click(point, args.button, 2 if cmd == "double-click" else getattr(args, "count", 1))
        return {"screen_point": dict(zip(("x", "y"), point))}
    if cmd == "type":
        input.type_text(args.text, session.checkpoint)
        return {"characters": len(args.text)}
    if cmd == "key":
        input.chord(args.chord)
        return {"chord": args.chord}
    if cmd == "drag":
        input.drag(args.start, args.end, args.duration, session.checkpoint)
        return {"from": args.start, "to": args.end, "duration": args.duration}
    if cmd == "window-set":
        rect, result = desktop.layout(target.window, args)
        target.window = replace(target.window, rect=rect)
        session.rect = rect
        return result
    if cmd == "wait":
        end = time.monotonic() + args.seconds
        while time.monotonic() < end:
            session.checkpoint()
            time.sleep(min(.05, max(0, end-time.monotonic())))
        return {"seconds": args.seconds}
    if cmd == "capture":
        return capture(target.window.rect, target=target, label=args.label)
    if cmd == "wait-for":
        def observe():
            session.checkpoint()
            return [n.to_json() for n in ax.nodes(target.window.window_id)]
        return wait_for(args, observe)
    raise UIControlError(f"Unknown action {cmd!r}")


def plan_action(row):
    cmd = row["type"].replace("_", "-")
    defaults = dict(contains=False, role=None, element_occurrence=None, duration=.4, at=None,
                    button="left", count=1, delta_x=0, margin=0, size=None, position=None,
                    preset=None, display=None, bounds=None, allow_partial=False, allow_constrained=False,
                    label=None, seconds=0, timeout=5, state="present")
    names = {"from": "start", "to": "end", "occurrence": "element_occurrence"}
    defaults.update({names.get(k, k): v for k, v in row.items() if k != "type"})
    return argparse.Namespace(command=cmd, **defaults)


def execute(args):
    desktop.enable_dpi()
    screens = desktop.displays()
    cmd = args.command
    if cmd == "doctor":
        return tool_info(screens)
    if not screens or not desktop.input_desktop_available():
        raise UIControlError("No interactive display. Sign in to the Windows desktop")
    control = cmd not in ("inspect", "wait-for", "windows", "displays", "capture") or getattr(args, "focus", False)
    plan = args.validated_plan if cmd == "run" else None
    with Session(screens[0].rect, control or bool(getattr(args, "chrome_url", None))) as session:
        if cmd == "displays":
            return {"displays": [s.to_json() for s in screens]}
        if cmd == "windows":
            rows = filter_windows(desktop.windows(args.all), app=args.app, title=args.title)
            return {"windows": [w.to_json() for w in rows]}
        if cmd == "capture" and (args.region or args.display is not None):
            rect = Rect(*args.region) if args.region else select_occurrence(screens, args.display, "display").rect
            session.rect = rect
            return {"capture": capture(rect, label=args.label, image_format=args.format, quality=args.quality)}
        if cmd == "open":
            app = application_path(args.application)
            session.checkpoint()
            previous = {w.window_id for w in desktop.windows()}
            subprocess.Popen([app, args.url], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            time.sleep(max(0, args.wait))
            deadline = time.monotonic() + 2
            expected = desktop.app_name(app).casefold()
            while True:
                session.checkpoint()
                foreground = gui.GetForegroundWindow()
                candidates = [w for w in desktop.windows() if w.app.casefold() == expected]
                window = next((w for w in candidates if w.window_id == foreground), None)
                if window is None:
                    created = [w for w in candidates if w.window_id not in previous]
                    choices = created or candidates
                    if len(choices) == 1:
                        window = choices[0]
                        desktop.focus(window)
                if window:
                    target = ResolvedTarget(window)
                    break
                if time.monotonic() >= deadline:
                    raise UIControlError("The requested application did not acquire foreground focus")
                time.sleep(.05)
            return {"url": args.url, "application": args.application, "target": target.to_json(), "collision_pauses": session.pauses}
        spec = target_from_mapping(plan.get("target")) if plan else target_from_args(args)
        target = resolve(spec, session)
        session.rect = target.window.rect
        if control or target.chrome_tab:
            activate(target, session)
        if cmd == "capture":
            return {"capture": capture(target.window.rect, target=target, label=args.label,
                                       image_format=args.format, quality=args.quality)}
        if cmd == "inspect":
            all_nodes = ax.nodes(target.window.window_id)
            elements = [n.to_json() for n in all_nodes if args.all or n.actions]
            if args.search:
                elements = [n for n in elements if args.search.casefold() in " ".join(
                    str(n[k] or "") for k in ("name", "description", "value")).casefold()]
            return {"target": target.to_json(), "total_nodes": len(all_nodes),
                    "elements": elements[:args.limit], "truncated": len(elements) > args.limit}
        if cmd == "wait-for":
            return {"target": target.to_json(), **action(args, target, session)}
        result = {}
        if cmd.startswith("chrome-"):
            from . import chrome
            result = chrome.inspect(args, target, session)
        elif cmd == "run":
            def perform(index, row):
                value = action(plan_action(row), target, session)
                return value["element"] if row["type"] == "press" else value
            result["actions"] = run_steps(plan["actions"], perform)
        elif cmd != "focus":
            result["result"] = action(args, target, session)
        if getattr(args, "capture_after", False):
            time.sleep(.18)
            result["capture"] = capture(target.window.rect, target=target, label="after-" + cmd)
        else:
            result["capture"] = None
        return {**result, "target": target.to_json(), "collision_pauses": session.pauses, "pointer_restored": True}
