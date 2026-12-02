"""Exercise the public CLI on a disposable Windows Forms window and save visual evidence."""
import argparse
import ctypes
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import uuid

from PIL import Image
import win32api
import win32con
import win32gui


def main():
    args = argparse.ArgumentParser()
    args.add_argument("--evidence", required=True, type=Path)
    args.add_argument("--cli", default="codex-ui")
    args.add_argument("--extended", action="store_true", help="Require and exercise a second native display")
    args.add_argument("--ocr", action="store_true", help="Require a click on a painted label through Tesseract")
    options = args.parse_args()
    evidence = options.evidence.resolve()
    evidence.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "CODEX_UI_SCREENSHOTS": str(evidence), "CODEX_UI_DEBUG": "1",
           "PYTHONIOENCODING": "utf-8"}

    def cli(*argv, success=True):
        run = subprocess.run([options.cli, *map(str, argv)], capture_output=True, encoding="utf-8", env=env, timeout=90)
        if run.returncode != (0 if success else 1):
            raise AssertionError(f"{argv}: {run.stdout} {run.stderr}")
        return json.loads(run.stdout)

    ctypes.windll.user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
    if options.extended and os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted":
        # Make screen pixels on the second monitor negative, as on a desktop
        # with the external monitor placed to the left of the primary.
        for handle, _, _ in win32api.EnumDisplayMonitors():
            info = win32api.GetMonitorInfo(handle)
            if not info["Flags"] & 1:
                mode = win32api.EnumDisplaySettings(info["Device"], win32con.ENUM_CURRENT_SETTINGS)
                mode.Position_x, mode.Position_y = -mode.PelsWidth, 0
                mode.Fields = win32con.DM_POSITION
                assert win32api.ChangeDisplaySettingsEx(info["Device"], mode, win32con.CDS_UPDATEREGISTRY) == 0
        time.sleep(.5)
    title = "codex-ui verification " + uuid.uuid4().hex[:10]
    proc = subprocess.Popen(["powershell.exe", "-NoProfile", "-STA", "-File",
                             Path(__file__).resolve().parents[1] / "tests/windows_playground.ps1", title])
    try:
        deadline = time.monotonic() + 30
        while not (hwnd := win32gui.FindWindow(None, title)) and time.monotonic() < deadline:
            time.sleep(.1)
        assert hwnd, "Windows Forms fixture did not appear"
        target = ["--window-id", hwnd]
        doctor = cli("doctor")
        assert doctor["accessibility_trusted"] and doctor["screen_capture_available"]
        screens = cli("displays")["displays"]
        assert screens and cli("windows", "--title", title)["windows"][0]["window_id"] == hwnd
        cli("focus", *target)
        cli("window-set", *target, "--bounds", 60, 60, 460, 300)
        text = "Hello Windows \u0394"
        rows = cli("inspect", *target, "--all")["elements"]
        assert any(n["role"] == "button" and n["name"] == "Activate demo" for n in rows), rows
        pointer = win32api.GetCursorPos()
        plan = {"schema_version": 1, "target": {"window_id": hwnd}, "actions": [
            {"type": "press", "name": "Message", "role": "text_field"},
            {"type": "key", "chord": "ctrl+a"}, {"type": "type", "text": text},
            {"type": "click_text", "role": "button", "text": "Activate demo"}]}
        cli("run", "--plan", json.dumps(plan), "--capture-after")
        cli("wait-for", *target, "--name", "Activated 1 - " + text)
        shot = cli("capture", *target, "--format", "png", "--label", "native-playground")["capture"]
        image = Image.open(shot["path"])
        assert image.size == (460, 300)
        assert (238, 241, 246) in [color for _, color in image.convert("RGB").getcolors(1000000)]
        button = next(n["frame_points"] for n in rows if n["name"] == "Activate demo")
        rect = shot["screen_rect_points"]
        pixel = (button["x"] - rect["x"] + button["width"]//2, button["y"] - rect["y"] + button["height"]//2)
        cli("click", *target, "--capture", shot["path"], "--pixel", *pixel)
        cli("wait-for", *target, "--name", "Activated 2 - " + text)
        cli("move", *target, "--normalized", .2, .2)
        cli("double-click", *target, "--window-point", 40, 60)
        scroll = cli("scroll", *target, "--delta-y", -120)["result"]
        assert scroll["delta_y"] == -120 and scroll["delta_x"] == 0 and len(scroll["screen_point"]) == 2
        cli("drag", *target, "--from", 110, 125, "--to", 140, 125)
        assert win32api.GetCursorPos() == pointer
        # An independent assistive input event exercises the same quiet-period
        # handling as hardware. The separate process observes the real overlay.
        pending = {**plan, "actions": [{"type": "wait", "seconds": 2}, {"type": "key", "chord": "tab"}]}
        started = time.monotonic()
        action = subprocess.Popen([options.cli, "run", "--plan", json.dumps(pending)],
                                  env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8")
        try:
            deadline = time.monotonic() + 15
            bars = []
            while len(bars) < 4 and time.monotonic() < deadline:
                bars = []
                def find_bar(h, unused):
                    if win32gui.GetClassName(h).startswith("CodexUiActivity") and win32gui.IsWindowVisible(h):
                        bars.append(h)
                    return True
                win32gui.EnumWindows(find_bar, None)
                time.sleep(.03)
            assert len(bars) == 4, bars
            time.sleep(.3)
            win32api.mouse_event(1, 1, 0, 0, 0)
            deadline = time.monotonic() + 3
            while win32gui.GetWindowText(bars[0]) != "codex-ui paused" and time.monotonic() < deadline:
                time.sleep(.03)
            assert win32gui.GetWindowText(bars[0]) == "codex-ui paused"
            stdout, stderr = action.communicate(timeout=20)
            assert action.returncode == 0, (stdout, stderr)
            assert json.loads(stdout)["collision_pauses"] >= 1 and time.monotonic() - started >= 3
            assert win32api.GetCursorPos() == pointer
        finally:
            if action.poll() is None:
                action.kill()
                action.wait()
        if options.extended:
            assert len(screens) >= 2, screens
            if os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted":
                assert any(s["rect_points"]["x"] < 0 for s in screens), screens
            scales = set()
            for index, screen in enumerate(screens, 3):
                cli("window-set", *target, "--preset", "center", "--display", screen["index"])
                sidecar = cli("capture", *target, "--format", "png", "--label", "display-" + str(screen["index"]))["capture"]
                geometry = sidecar["screen_rect_points"]
                assert geometry["x"] >= screen["rect_points"]["x"]
                assert geometry["y"] >= screen["rect_points"]["y"]
                assert geometry["x"] + geometry["width"] <= screen["rect_points"]["x"] + screen["rect_points"]["width"]
                # Per-monitor UI scaling may move the control within the window.
                dest = next(n["frame_points"] for n in cli("inspect", *target)["elements"] if n["name"] == "Activate demo")
                px = dest["x"] - geometry["x"] + dest["width"] // 2
                py = dest["y"] - geometry["y"] + dest["height"] // 2
                cli("click", *target, "--capture", sidecar["path"], "--pixel", px, py)
                cli("wait-for", *target, "--name", f"Activated {index} - " + text)
                scale = ctypes.c_int()
                handle = ctypes.c_void_p(int(win32api.MonitorFromWindow(hwnd)))
                assert ctypes.windll.shcore.GetScaleFactorForMonitor(handle, ctypes.byref(scale)) == 0
                scales.add(scale.value)
                print(f"Verified {scale.value}% monitor {screen['index']} at {geometry} and window DPI {ctypes.windll.user32.GetDpiForWindow(hwnd)}")
                assert win32api.GetCursorPos() == pointer
            if os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted":
                assert len(scales) >= 2, f"Expected mixed display scales, got {scales}"
        if options.ocr:
            cli("window-set", *target, "--preset", "center", "--display", 1)
            clicked = cli("click-text", "Confirm", *target)["result"]
            assert clicked["method"] == "ocr" and Path(clicked["capture"]["path"]).is_file(), clicked
            cli("wait-for", *target, "--name", "OCR activated")
            assert win32api.GetCursorPos() == pointer
            print("Verified OCR against a painted control and observed its click handler.")
        failure = cli("run", "--plan", json.dumps({**plan, "actions": [
            {"type": "move", "at": [120, 120]}, {"type": "press", "name": "missing"}]}), success=False)
        assert failure["schema_version"] == 1 and win32api.GetCursorPos() == pointer
        assert failure["error"]["step_index"] == 2 and failure["completed_actions"][0]["type"] == "move"
        print(json.dumps({"doctor": doctor, "text_verified": text, "image_size": image.size,
                          "pointer_restored_after_success_and_error": True}))
    finally:
        proc.terminate()
        proc.wait(timeout=10)


if __name__ == "__main__":
    if sys.platform != "win32":
        raise SystemExit("Requires an interactive Windows desktop")
    main()
