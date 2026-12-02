"""Exercise existing-session Chrome, using an isolated interactive playground profile."""
import argparse
import json
from pathlib import Path
import subprocess
import tempfile
import time

from codex_ui.backends.windows import accessibility as ax, desktop, input


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--chrome", required=True)
    parser.add_argument("--evidence", type=Path, required=True)
    args = parser.parse_args()
    desktop.enable_dpi()
    args.evidence.mkdir(parents=True, exist_ok=True)
    url = (Path(__file__).resolve().parents[1] / "examples/playground.html").as_uri()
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
            desktop.focus(window)
            for panel in ("page", "console"):
                if panel == "console":
                    input.chord("ctrl+shift+j")
                time.sleep(1.2)
                rows = ax.nodes(window.window_id)
                (args.evidence / (panel + "-uia.json")).write_text(json.dumps([
                    {**n.data, "native_role": n.native_role, "depth": n.depth} for n in rows], indent=1), encoding="utf-8")
            input.chord("f12")
            print("Chrome playground and developer tools inspected", flush=True)
        finally:
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL)
            proc.wait(timeout=15)


if __name__ == "__main__":
    main()
