"""Build repeatable portable Windows launchers and first-party package manifests."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from codex_ui import __version__

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", help="Check the committed Scoop manifest")
    args = parser.parse_args()
    dist = ROOT / "dist"
    release = f"https://github.com/ensomniac/codex-ui/releases/download/v{__version__}"
    scoop = {"version": __version__, "description": "Native desktop control for agents",
             "homepage": "https://github.com/ensomniac/codex-ui", "license": "MIT",
             "depends": "main/uv", "architecture": {}, "bin": "codex-ui.exe"}
    installers = []
    with tempfile.TemporaryDirectory() as temp:
        tmp = Path(temp)
        shutil.copy(ROOT / "packaging/windows/launcher.go", tmp)
        shutil.copy(dist / f"ensomniac_codex_ui-{__version__}-py3-none-any.whl", tmp / "package.whl")
        for arch, scoop_arch, winget_arch in (("amd64", "64bit", "x64"), ("arm64", "arm64", "arm64")):
            name = f"codex-ui-{__version__}-windows-{winget_arch}.exe"
            env = {**os.environ, "GOOS": "windows", "GOARCH": arch, "CGO_ENABLED": "0",
                   "GOWORK": "off", "GOFLAGS": "", "GOTOOLCHAIN": "go1.26.11"}
            subprocess.run(["go", "build", "-trimpath", "-buildvcs=false", "-ldflags",
                            f"-s -w -buildid= -X main.version={__version__}", "-o", dist / name,
                            "launcher.go"], cwd=tmp, env=env, check=True)
            digest = hashlib.sha256((dist / name).read_bytes()).hexdigest()
            url = f"{release}/{name}"
            scoop["architecture"][scoop_arch] = {"url": f"{url}#/codex-ui.exe", "hash": digest}
            installers.append(f"  - Architecture: {winget_arch}\n    InstallerUrl: {url}\n    InstallerSha256: {digest.upper()}\n")
    manifest = json.dumps(scoop, indent=2) + "\n"
    bucket = ROOT / "bucket/codex-ui.json"
    if args.check:
        if bucket.read_text(encoding="utf-8") != manifest:
            raise SystemExit("Scoop manifest differs from built and hashed Windows binaries")
    else:
        bucket.write_text(manifest, encoding="utf-8")
    (dist / "codex-ui-scoop.json").write_text(manifest, encoding="utf-8")
    (dist / "codex-ui-winget.yaml").write_text(f"""PackageIdentifier: Ensomniac.CodexUI
PackageVersion: {__version__}
PackageLocale: en-US
Publisher: Ensomniac
PackageName: codex-ui
License: MIT
ShortDescription: Native desktop control for agents
PackageUrl: https://github.com/ensomniac/codex-ui
InstallerType: portable
Scope: user
Commands:
  - codex-ui
Dependencies:
  PackageDependencies:
    - PackageIdentifier: astral-sh.uv
Installers:
{''.join(installers)}ManifestType: singleton
ManifestVersion: 1.10.0
""", encoding="utf-8")


if __name__ == "__main__":
    main()
