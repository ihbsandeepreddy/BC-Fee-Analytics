"""Build the portable Windows package: ``python packaging/build_windows.py``.

The package is a zip holding the official python.org "embeddable" Python, the libraries in
``requirements-windows.txt`` and the app, started by ``.cmd`` files. There is no custom
``.exe``, because Windows Smart App Control blocks unsigned programs. The user needs no
Python, Git or Node.js.

Needs on the build machine: Python with pip, a built desktop app (``npm run build`` in
``desktop/``) and internet access to python.org and PyPI.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGING = ROOT / "packaging"
PYTHON_VERSION = "3.13.17"
PYTHON_URL = (
    f"https://www.python.org/ftp/python/{PYTHON_VERSION}/python-{PYTHON_VERSION}-embed-amd64.zip"
)
_SKIP = shutil.ignore_patterns("__pycache__", "*.pyc", ".pytest_cache", "tests")


def version() -> str:
    sys.path.insert(0, str(ROOT / "src"))
    from bcfee import __version__

    return __version__


def fetch_python(cache: Path) -> Path:
    cache.mkdir(parents=True, exist_ok=True)
    out = cache / PYTHON_URL.rsplit("/", 1)[1]
    if not out.exists():
        print(f"downloading {PYTHON_URL}")
        part = out.with_suffix(".part")
        urllib.request.urlretrieve(PYTHON_URL, part)
        part.replace(out)
    return out


def check_signature(exe: Path) -> None:
    """The interpreter must carry the Python Software Foundation's valid signature."""
    cmd = (
        f"$s = Get-AuthenticodeSignature -LiteralPath '{exe}'; "
        '"$($s.Status)|$($s.SignerCertificate.Subject)"'
    )
    # Run from PowerShell 7 (as on GitHub's Windows runners), Windows PowerShell inherits
    # PSModulePath and then cannot load its own Microsoft.PowerShell.Security module, so
    # Get-AuthenticodeSignature returns nothing. Give it a clean module path.
    env = {k: v for k, v in os.environ.items() if k.upper() != "PSMODULEPATH"}
    res = subprocess.run(
        ["powershell", "-NoProfile", "-Command", cmd], capture_output=True, text=True, env=env
    )
    out = res.stdout.strip()
    if not out.startswith("Valid|") or "Python Software Foundation" not in out:
        raise SystemExit(
            f"{exe.name} is not signed by the Python Software Foundation: {out}\n"
            f"{res.stderr.strip()}"
        )


def build(out_dir: Path) -> Path:
    dist = ROOT / "desktop" / "dist" / "index.html"
    if not dist.exists():
        raise SystemExit("desktop/dist is missing: run 'npm ci' and 'npm run build' in desktop/")
    name = f"BCFee-{version()}-windows-x64"
    stage = out_dir / name
    if stage.exists():
        shutil.rmtree(stage)
    app = stage / "app"

    python = stage / "python"
    with zipfile.ZipFile(fetch_python(out_dir / "cache")) as z:
        z.extractall(python)
    check_signature(python / "python.exe")
    minor = "".join(PYTHON_VERSION.split(".")[:2])
    # The ._pth file is the whole import path: nothing from the user's own Python leaks in.
    (python / f"python{minor}._pth").write_text(
        f"python{minor}.zip\n.\nLib\\site-packages\n..\\app\\src\n", encoding="ascii"
    )
    subprocess.run(
        [
            sys.executable,
            "-m",
            "pip",
            "install",
            "--quiet",
            "--no-deps",
            "--retries",
            "10",
            "--resume-retries",
            "20",
            "--timeout",
            "60",
            "--only-binary=:all:",
            "--platform",
            "win_amd64",
            "--python-version",
            PYTHON_VERSION,
            "--implementation",
            "cp",
            "--target",
            str(python / "Lib" / "site-packages"),
            "-r",
            str(PACKAGING / "requirements-windows.txt"),
        ],  # fmt: skip
        check=True,
    )
    # pip's command launchers are unsigned .exe files that nothing here uses.
    shutil.rmtree(python / "Lib" / "site-packages" / "bin", ignore_errors=True)

    shutil.copytree(ROOT / "src" / "bcfee", app / "src" / "bcfee", ignore=_SKIP)
    shutil.rmtree(app / "src" / "bcfee" / "ui")  # the Streamlit app is not in the package
    shutil.copytree(
        ROOT / "checks", app / "checks", ignore=shutil.ignore_patterns("__pycache__", "tests")
    )
    shutil.copytree(ROOT / "desktop" / "dist", app / "desktop" / "dist")
    shutil.copy2(PACKAGING / "selfcheck.py", app / "selfcheck.py")
    guide = (ROOT / "docs" / "USER_GUIDE.md").read_text(encoding="utf-8")
    (stage / "USER GUIDE.txt").write_text(guide, encoding="utf-8-sig", newline="\r\n")
    for f in sorted((PACKAGING / "windows").iterdir()):
        # cmd.exe needs CRLF whatever the checkout used.
        text = f.read_text(encoding="utf-8").replace("\r\n", "\n")
        (stage / f.name).write_text(text, encoding="utf-8", newline="\r\n")

    zip_path = Path(shutil.make_archive(str(out_dir / name), "zip", out_dir, name))
    print(f"built {zip_path} ({zip_path.stat().st_size / 1e6:.0f} MB)")
    return zip_path


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, default=ROOT / "build" / "windows")
    build(ap.parse_args().out.resolve())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
