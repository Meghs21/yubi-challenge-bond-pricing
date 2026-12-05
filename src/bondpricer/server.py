"""Local web app: ``python -m bondpricer serve`` -> http://127.0.0.1:8000

Standard library only (no new pinned dependency). Serves the static site in
``web/``, the engine sources the in-browser mode loads, the sample data, and
``POST /api/<route>`` backed by :func:`bondpricer.api.handle`.
"""
from __future__ import annotations

import json
import mimetypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

from . import api

ROOT = Path(__file__).resolve().parents[2]
PKG = Path(__file__).resolve().parent
MOUNTS = {                       # url prefix -> directory (read-only, no traversal)
    "/engine/bondpricer/": PKG,
    "/data/sample/": ROOT / "data" / "sample",
    "/": ROOT / "web",
}
MAX_BODY = api.MAX_CSV_BYTES + 1_000_000


def engine_manifest() -> dict:
    return {"files": sorted(p.name for p in PKG.glob("*.py")), "data": ["bonds.csv", "market.json"]}


def resolve(url_path: str) -> Path | None:
    path = unquote(urlparse(url_path).path)
    if path == "/engine/manifest.json":
        return None
    for prefix, base in MOUNTS.items():
        if path.startswith(prefix):
            rel = path[len(prefix):] or "index.html"
            target = (base / rel).resolve()
            if base.resolve() in target.parents and target.is_file():
                return target
            return None
    return None


class Handler(BaseHTTPRequestHandler):
    server_version = "bondpricer"

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        if urlparse(self.path).path == "/engine/manifest.json":
            self._send(200, json.dumps(engine_manifest()).encode(), "application/json")
            return
        if urlparse(self.path).path == "/api/health":
            self._send(200, api.handle("health").encode(), "application/json")
            return
        target = resolve(self.path)
        if target is None:
            self._send(404, b"not found", "text/plain; charset=utf-8")
            return
        ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        if target.suffix == ".py":
            ctype = "text/plain"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
            ctype += "; charset=utf-8"
        self._send(200, target.read_bytes(), ctype)

    def do_POST(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if not path.startswith("/api/"):
            self._send(404, b"not found", "text/plain; charset=utf-8")
            return
        n = int(self.headers.get("Content-Length") or 0)
        if n > MAX_BODY:
            self._send(413, b'{"ok":false,"errors":[{"stage":"request","error":"request too large"}]}',
                       "application/json")
            return
        body = self.rfile.read(n).decode("utf-8", "replace")
        self._send(200, api.handle(path[len("/api/"):], body).encode("utf-8"), "application/json")

    def log_message(self, fmt: str, *args) -> None:  # quieter console
        if not str(args[0]).startswith("GET /engine"):
            super().log_message(fmt, *args)


def build_site(out: str | Path) -> Path:
    """Static copy of the web app for GitHub Pages: same URL layout as ``serve``,
    minus /api (the page then runs this package in the browser via Pyodide)."""
    import shutil
    out = Path(out)
    if out.exists():
        shutil.rmtree(out)
    shutil.copytree(ROOT / "web", out)
    (out / "engine" / "bondpricer").mkdir(parents=True)
    for p in PKG.glob("*.py"):
        shutil.copy2(p, out / "engine" / "bondpricer" / p.name)
    (out / "engine" / "manifest.json").write_text(json.dumps(engine_manifest()), encoding="utf-8")
    (out / "data" / "sample").mkdir(parents=True)
    for name in engine_manifest()["data"]:
        shutil.copy2(ROOT / "data" / "sample" / name, out / "data" / "sample" / name)
    (out / ".nojekyll").write_text("", encoding="utf-8")
    return out


def serve(host: str = "127.0.0.1", port: int = 8000) -> None:
    httpd = ThreadingHTTPServer((host, port), Handler)
    print(f"bondpricer web app on http://{'127.0.0.1' if host == '0.0.0.0' else host}:{port}  (Ctrl+C to stop)")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
