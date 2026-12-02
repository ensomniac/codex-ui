"""Keep a running Windows console launcher usable while upgrading its runtime."""
from importlib.metadata import PackageNotFoundError, distribution
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

from ._version import __version__
from .models import UIControlError


def runtime_root():
    # Record the active runtime in the owning wheel's versioned metadata. A
    # normal manager upgrade selects its new distribution automatically.
    name = f"ensomniac_codex_ui-{__version__}.dist-info"
    return Path(distribution("ensomniac-codex-ui").locate_file(name)) / "codex-ui-updates"


def active_python():
    try:
        root = runtime_root()
        marker = root / "active"
        name = marker.read_text(encoding="ascii").strip()
    except (FileNotFoundError, PackageNotFoundError):
        # Running directly from a source checkout has no installed distribution.
        return None
    if not re.fullmatch(r"runtime-[a-zA-Z0-9_-]+", name):
        raise UIControlError(f"Invalid Windows update record in {marker}")
    python = root / name / "Scripts" / "python.exe"
    if not python.is_file():
        raise UIControlError(f"Missing updated Python runtime at {python}")
    return python


def install_runtime(wheel, version):
    from .lifecycle import run_installer

    root = runtime_root()
    root.mkdir(parents=True, exist_ok=True)
    runtime = Path(tempfile.mkdtemp(prefix="runtime-", dir=root))
    ready = False
    try:
        python = runtime / "Scripts" / "python.exe"
        if uv := shutil.which("uv"):
            run_installer([uv, "venv", "--python", sys._base_executable, str(runtime)])
            run_installer([uv, "pip", "install", "--python", str(python), str(wheel)])
        else:
            run_installer([sys._base_executable, "-m", "venv", str(runtime)])
            run_installer([str(python), "-m", "pip", "install", str(wheel)])
        actual = subprocess.check_output([str(python), "-I", "-m", "codex_ui", "--version"], text=True).strip()
        if actual != f"codex-ui {version}":
            raise UIControlError(f"Updated Windows runtime returned {actual!r}")
        # Independent concurrent installations only publish fully working runtimes.
        marker = runtime / "ready"
        marker.write_text(runtime.name, encoding="ascii")
        os.replace(marker, root / "active")
        ready = True
    finally:
        if not ready:
            shutil.rmtree(runtime, ignore_errors=True)
