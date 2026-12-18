"""End-to-end check of a built or installed Windows package, on synthetic data only.

    python packaging/smoke_package.py <package folder> [--port 8599]

Starts the app with the package's own Python, as ``Start BC Fee Analytics.cmd`` does, in a
temporary workspace, then through its API: creates the synthetic demo (load, Basic Analytics and
Fraud Risk Analytics tests), runs the Basic Analytics tests again, exports the Excel
workbook and the PDF summary and
downloads both. It also checks that a second start reopens the running app, that the page
holds no token, and that the upload limit answers 413. Standard library only;
exits 0 when everything passed.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class Api:
    def __init__(self, url: str):
        base, _, query = url.partition("?")
        self.base = base.rstrip("/")
        self.token = query.removeprefix("t=")

    def call(self, method: str, path: str, body=None, headers=None):
        data = json.dumps(body).encode() if body is not None else None
        h = {"X-Bcfee-Token": self.token, "Content-Type": "application/json", **(headers or {})}
        req = urllib.request.Request(self.base + "/api" + path, data, h, method=method)
        with OPENER.open(req, timeout=900) as r:
            raw = r.read()
            return json.loads(raw) if r.headers.get_content_type() == "application/json" else raw

    def wait(self, job: dict) -> dict:
        while job["state"] not in ("done", "failed"):
            time.sleep(2)
            job = self.call("GET", f"/jobs/{job['id']}")
        if job["state"] != "done":
            raise SystemExit(f"{job['kind']} failed: {job['error']}")
        print(f"  {job['kind']}: {job['result']['by_status']}")
        return job["result"]


def start(python: Path, cwd: Path, args: list[str], env: dict) -> tuple[subprocess.Popen, str]:
    proc = subprocess.Popen(
        [str(python), "-m", "bcfee", "desktop", "--no-browser", *args],
        cwd=cwd,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    deadline = time.time() + 120
    out = ""
    while time.time() < deadline:
        line = proc.stdout.readline()
        if not line:
            break
        out += line
        m = re.search(r"http://127\.0\.0\.1:\d+/\?t=[\w-]+", line)
        if m:
            return proc, m[0]
    proc.kill()
    raise SystemExit(f"the app did not start:\n{out}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("package", type=Path, help="folder with python\\ and app\\")
    ap.add_argument("--port", type=int, default=8599)
    a = ap.parse_args()
    pkg = a.package.resolve()
    python = pkg / "python" / ("python.exe" if os.name == "nt" else "bin/python3")
    t0 = time.time()
    with tempfile.TemporaryDirectory() as tmp:
        ws = Path(tmp) / "ws"
        env = {**os.environ, "LOCALAPPDATA": str(Path(tmp) / "appdata")}
        env.pop("PYTHONPATH", None)
        proc, url = start(python, pkg, ["--workspace", str(ws), "--port", str(a.port)], env)
        try:
            print(f"started: {url.split('?')[0]}")
            api = Api(url)
            page = OPENER.open(api.base + "/", timeout=30).read().decode()
            assert api.token not in page, "the page must not contain the token"
            assert '<div id="root">' in page, "the built screens are missing"

            print("demo, checks and exports:")
            r = api.wait(api.call("POST", "/demo", {"name": "smoke", "loans": 1000}))
            name = r["name"]
            assert len(api.call("GET", f"/e/{name}/loads")) > 0
            r2 = api.wait(api.call("POST", f"/e/{name}/runs", {"sheets": ["a4a"]}))
            ck = api.call("GET", f"/e/{name}/runs/{r2['run_id']}/checks")
            assert len(ck["checks"]) >= 44, len(ck["checks"])
            for kind in ("xlsx", "pdf"):
                api.call("POST", f"/e/{name}/exports", {"run_id": r2["run_id"], "kind": kind})
            files = api.call("GET", f"/e/{name}/exports")
            # Exports also list folders of exception CSVs (no extension); check the files.
            docs = [f for f in files if not f.get("folder")]
            assert {f["file"].rsplit(".", 1)[-1] for f in docs} == {"xlsx", "pdf"}, files
            for f in docs:
                q = urllib.request.quote(f["path"])
                data = api.call("GET", f"/e/{name}/exports/file?path={q}")
                magic = b"%PDF" if f["file"].endswith(".pdf") else b"PK\x03\x04"
                assert data[:4] == magic, f["file"]
                print(f"  {f['file']}: {len(data):,} bytes")

            print("second start reopens the running app:")
            again = subprocess.run(
                [str(python), "-m", "bcfee", "desktop", "--no-browser", "--workspace", str(ws),
                 "--port", str(a.port)],
                cwd=pkg, env=env, capture_output=True, text=True, timeout=60,
            )  # fmt: skip
            assert again.returncode == 0, again.stdout + again.stderr
            assert api.token in again.stdout, again.stdout
            print("  ok")

            print("upload limit:")
            req = urllib.request.Request(
                api.base + f"/api/e/{name}/upload?file=x.csv",
                b"",
                {"X-Bcfee-Token": api.token, "Content-Length": str(2 * 1024**3)},
                method="POST",
            )
            try:
                OPENER.open(req, timeout=30)
                raise SystemExit("an over-limit upload was accepted")
            except urllib.error.HTTPError as exc:
                assert exc.code == 413, exc.code
            print("  413 as expected")
        finally:
            proc.kill()
            proc.wait(30)
    print(f"package smoke test passed in {time.time() - t0:.0f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
