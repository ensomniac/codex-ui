"""Exercise existing-session Chrome, using an isolated interactive playground profile."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time

from PIL import ImageGrab
import win32clipboard as clipboard

from codex_ui.backends.windows import accessibility as ax, desktop, input


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--chrome", required=True)
    parser.add_argument("--evidence", type=Path, required=True)
    args = parser.parse_args()
    desktop.enable_dpi()
    args.evidence.mkdir(parents=True, exist_ok=True)
    url = (Path(__file__).resolve().parents[1] / "examples/playground.html").as_uri()
    if os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted":
        # Use the default browser profile only on the disposable test host.
        initial = subprocess.Popen([args.chrome, "--no-first-run", "--no-default-browser-check", "about:blank"],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            deadline = time.monotonic() + 20
            while not any(w.app == "Google Chrome" for w in desktop.windows()) and time.monotonic() < deadline:
                time.sleep(.1)
            opened = subprocess.run(["codex-ui", "open", url, "--application", args.chrome, "--wait", "10"],
                                    capture_output=True, text=True, timeout=20)
            assert opened.returncode == 0, (opened.stdout, opened.stderr)
            opened_window = json.loads(opened.stdout)["target"]["window"]
            deadline = time.monotonic() + 8
            while "codex-ui Playground" not in desktop.gui.GetWindowText(opened_window["window_id"]) and time.monotonic() < deadline:
                time.sleep(.08)
            assert "codex-ui Playground" in desktop.gui.GetWindowText(opened_window["window_id"])
        finally:
            subprocess.run(["taskkill", "/PID", str(initial.pid), "/T", "/F"], capture_output=True)
            initial.wait(timeout=15)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as profile:
        proc = subprocess.Popen([args.chrome, "--user-data-dir=" + profile, "--no-first-run",
                                 "--no-default-browser-check", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                wins = [w for w in desktop.windows() if "codex-ui Playground" in w.title]
                if wins:
                    break
                time.sleep(.2)
            assert len(wins) == 1, [(w.app, w.title) for w in desktop.windows()]
            window = wins[0]
            env = {**os.environ, "CODEX_UI_SCREENSHOTS": str(args.evidence), "CODEX_UI_DEBUG": "1",
                   "PYTHONIOENCODING": "utf-8"}
            target = ["--chrome-url", "codex-ui/examples/playground.html"]

            def cli(command, *argv):
                run = subprocess.run(["codex-ui", command, *target, *argv], capture_output=True,
                                     encoding="utf-8", env=env, timeout=75)
                if run.returncode:
                    raise AssertionError(f"{command}: {run.stdout} {run.stderr}")
                return json.loads(run.stdout)

            try:
                subprocess.run([args.chrome, "--user-data-dir=" + profile, "about:blank"], check=True,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15)
                deadline = time.monotonic() + 8
                while "codex-ui Playground" in desktop.gui.GetWindowText(window.window_id) and time.monotonic() < deadline:
                    time.sleep(.08)
                assert "codex-ui Playground" not in desktop.gui.GetWindowText(window.window_id)
                selected = cli("focus")["target"]["chrome_tab"]
                assert selected["url"] == url and selected["tab_index"] != selected["active_tab_index"], selected
                cli("press", "--role", "button", "--name", "Activate demo")
                cli("wait-for", "--contains", "--name", "Activated 1 time")
                cli("capture", "--label", "browser-playground", "--format", "png")
                fmt = clipboard.RegisterClipboardFormat("codex-ui-acceptance-binary")
                clipboard.OpenClipboard(window.window_id)
                try:
                    clipboard.EmptyClipboard()
                    clipboard.SetClipboardData(clipboard.CF_UNICODETEXT, "Clipboard before inspection")
                    clipboard.SetClipboardData(fmt, b"binary\x00state\xff")
                finally:
                    clipboard.CloseClipboard()
                result = cli("chrome-eval", "--keep-open", "(console.warn('codex-ui browser evidence'), document.title)")
                assert result["result"]["value"] == "codex-ui Playground", result
                output = cli("chrome-console", "--level", "warning", "--search", "codex-ui browser evidence")
                assert output["result"]["matched_count"] == 1, output
                elements_tab = next(n for n in ax.nodes(window.window_id) if n.data["id"] == "tab-elements")
                elements_tab.activate("select")
                time.sleep(.3)
                checked = cli("chrome-eval", "document.title")
                assert checked["devtools"]["original_panel"] == "tab-elements" and checked["devtools"]["kept_open"]
                assert any(n.data["id"] == "tab-elements" and n.data["selected"] for n in ax.nodes(window.window_id))
                input.chord("f12")
                time.sleep(.4)
                dom = cli("chrome-dom", "--selector", "#result")
                assert dom["result"]["dom"]["roots"][0]["text"].startswith("Activated 1 time"), dom
                clipboard.OpenClipboard(window.window_id)
                try:
                    assert clipboard.GetClipboardData(clipboard.CF_UNICODETEXT) == "Clipboard before inspection"
                    assert clipboard.GetClipboardData(fmt).startswith(b"binary\x00state\xff")
                finally:
                    clipboard.CloseClipboard()
                assert not any(n.data["id"] == "tab-console" for n in ax.nodes(window.window_id))
            except BaseException:
                if os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted":
                    grab = ImageGrab.grab(all_screens=True)
                    grab.thumbnail((1024, 768))
                    grab.save(args.evidence / "runner-desktop.png")
                if not any(n.data["id"] == "tab-console" for n in ax.nodes(window.window_id)) and desktop.gui.GetForegroundWindow() == window.window_id:
                    input.chord("ctrl+shift+j")
                    time.sleep(1)
                raise
            finally:
                rows = ax.nodes(window.window_id)
                (args.evidence / "browser-uia.json").write_text(json.dumps([
                    {**n.data, "native_role": n.native_role, "depth": n.depth} for n in rows], indent=1), encoding="utf-8")
        finally:
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL)
            proc.wait(timeout=15)


if __name__ == "__main__":
    main()
