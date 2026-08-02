"""Local web UI for browsing the library by year and month.

Security notes, because this server can trigger deletion from iCloud:

* It binds to 127.0.0.1 only, so nothing outside this Mac can reach it.
* Every /api/ request must carry a random token minted at startup in an
  X-Auth-Token header. A custom header cannot be attached to a cross-origin
  request without a CORS preflight, which this server always refuses -- so a
  malicious page you happen to have open cannot drive this API.
* The Host header is checked to blunt DNS-rebinding attacks.
* Deletion additionally re-verifies server-side and requires the exact typed
  phrase. The browser is never trusted to decide that deleting is safe.
"""

from __future__ import annotations

import json
import mimetypes
import secrets
import threading
import webbrowser
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

WEB_ROOT = Path(__file__).parent / "web"
ALLOWED_HOSTS = {"127.0.0.1", "localhost", "[::1]"}
MAX_BODY = 64 * 1024


class AppContext:
    """Everything the request handler needs, assembled by the launcher."""

    def __init__(self, inventory, runner, dest, library_label, token, demo=False):
        self.inventory = inventory
        self.runner = runner
        self.dest = dest
        self.library_label = library_label
        self.token = token
        self.demo = demo


class Handler(BaseHTTPRequestHandler):
    server_version = "PhotoExporter"
    sys_version = ""

    def __init__(self, *args, context: AppContext, **kwargs):
        self.context = context
        super().__init__(*args, **kwargs)

    # --- plumbing -------------------------------------------------------

    def log_message(self, format, *args):  # noqa: A002 - silence default logging
        pass

    def _host_ok(self) -> bool:
        host = (self.headers.get("Host") or "").split(":")[0]
        return host in ALLOWED_HOSTS

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        # This UI must never be embedded or cached by anything else.
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _json(self, status: int, payload: dict) -> None:
        self._send(status, json.dumps(payload).encode(), "application/json; charset=utf-8")

    def _error(self, status: int, message: str) -> None:
        self._json(status, {"error": message})

    def _authorised(self) -> bool:
        return secrets.compare_digest(
            self.headers.get("X-Auth-Token", ""), self.context.token
        )

    def _read_body(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        if length > MAX_BODY:
            raise ValueError("request body too large")
        return json.loads(self.rfile.read(length).decode("utf-8"))

    # --- routing --------------------------------------------------------

    def do_OPTIONS(self) -> None:  # noqa: N802
        # Refuse CORS preflight outright: no other origin may talk to this API.
        self._error(403, "cross-origin requests are not allowed")

    def do_GET(self) -> None:  # noqa: N802
        if not self._host_ok():
            self._error(403, "invalid host")
            return

        parsed = urlparse(self.path)
        path = parsed.path

        if path == "/" or path == "/index.html":
            self._serve_index(parsed)
            return
        if path.startswith("/static/"):
            self._serve_static(path[len("/static/"):])
            return
        if path.startswith("/api/"):
            if not self._authorised():
                self._error(401, "missing or invalid token")
                return
            self._serve_api_get(path)
            return
        self._error(404, "not found")

    def do_POST(self) -> None:  # noqa: N802
        if not self._host_ok():
            self._error(403, "invalid host")
            return

        origin = self.headers.get("Origin")
        if origin and urlparse(origin).hostname not in ALLOWED_HOSTS:
            self._error(403, "cross-origin requests are not allowed")
            return

        if not self.path.startswith("/api/"):
            self._error(404, "not found")
            return
        if not self._authorised():
            self._error(401, "missing or invalid token")
            return

        try:
            body = self._read_body()
        except (ValueError, json.JSONDecodeError) as exc:
            self._error(400, f"bad request body: {exc}")
            return

        self._serve_api_post(self.path, body)

    # --- pages ----------------------------------------------------------

    def _serve_index(self, parsed) -> None:
        token = (parse_qs(parsed.query).get("token") or [""])[0]
        if not secrets.compare_digest(token, self.context.token):
            self._send(
                403,
                b"<h1>403</h1><p>Open this page using the link printed in the "
                b"terminal &mdash; it carries the one-time access token.</p>",
                "text/html; charset=utf-8",
            )
            return

        html = (WEB_ROOT / "index.html").read_text(encoding="utf-8")
        # The token travels to the page here, and the page keeps it in memory
        # only; it is never written to storage where another tab could read it.
        html = html.replace("__TOKEN__", self.context.token)
        html = html.replace("__DEMO__", "true" if self.context.demo else "false")
        self._send(200, html.encode("utf-8"), "text/html; charset=utf-8")

    def _serve_static(self, relative: str) -> None:
        target = (WEB_ROOT / relative).resolve()
        if not target.is_file() or WEB_ROOT.resolve() not in target.parents:
            self._error(404, "not found")
            return
        content_type = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        self._send(200, target.read_bytes(), f"{content_type}; charset=utf-8")

    # --- api ------------------------------------------------------------

    def _serve_api_get(self, path: str) -> None:
        context = self.context
        parts = [p for p in path.split("/") if p][1:]  # drop "api"

        if parts == ["state"]:
            active = context.runner.active_job()
            self._json(200, {
                "library": context.library_label,
                "destination": str(context.dest),
                "demo": context.demo,
                "totals": context.inventory.totals(),
                "active_job": active.to_dict() if active else None,
            })
            return

        if parts == ["years"]:
            self._json(200, {"years": context.inventory.years()})
            return

        if len(parts) == 2 and parts[0] == "year":
            summary = context.inventory.year(int(parts[1]))
            if summary is None:
                self._error(404, "no such year")
                return
            self._json(200, summary)
            return

        if len(parts) == 3 and parts[0] == "month":
            summary = context.inventory.month(int(parts[1]), int(parts[2]))
            if summary is None:
                self._error(404, "no such month")
                return
            self._json(200, summary)
            return

        if len(parts) == 2 and parts[0] == "job":
            job = context.runner.get(parts[1])
            if job is None:
                self._error(404, "no such job")
                return
            self._json(200, job.to_dict())
            return

        self._error(404, "not found")

    def _serve_api_post(self, path: str, body: dict) -> None:
        context = self.context

        if path == "/api/refresh":
            context.inventory.load(force=True)
            self._json(200, {"ok": True, "totals": context.inventory.totals()})
            return

        if path == "/api/job":
            self._start_job(body)
            return

        self._error(404, "not found")

    def _start_job(self, body: dict) -> None:
        context = self.context
        kind = body.get("kind")
        try:
            year = int(body["year"])
            month = int(body["month"])
        except (KeyError, TypeError, ValueError):
            self._error(400, "year and month are required")
            return

        if kind == "delete":
            # Re-checked server-side; the UI's own confirmation is not enough.
            expected = f"DELETE {year:04d}-{month:02d}"
            if body.get("confirm") != expected:
                self._error(400, f"confirmation phrase must be exactly '{expected}'")
                return
            if context.demo:
                self._error(
                    403,
                    "Demo mode will not delete anything. Restart without --demo "
                    "to work with your real library.",
                )
                return

        options = {
            "include_edited": bool(body.get("include_edited", True)),
            "include_raw": bool(body.get("include_raw", True)),
            "download_missing": bool(body.get("download_missing", False)),
        }

        try:
            job = context.runner.start(kind, year, month, **options)
        except ValueError as exc:
            self._error(400, str(exc))
            return
        except RuntimeError as exc:
            self._error(409, str(exc))
            return

        self._json(202, job.to_dict())


def serve(context: AppContext, port: int = 0, open_browser: bool = True) -> None:
    """Run the UI until interrupted. Port 0 picks a free port."""
    handler = partial(Handler, context=context)
    httpd = ThreadingHTTPServer(("127.0.0.1", port), handler)
    actual_port = httpd.server_address[1]
    url = f"http://127.0.0.1:{actual_port}/?token={context.token}"

    print(f"Library:     {context.library_label}")
    print(f"Destination: {context.dest}")
    if context.demo:
        print("Mode:        DEMO -- synthetic data, your library is not touched")
    print()
    print("Photo Exporter is running at:")
    print(f"  {url}")
    print()
    print("This address is reachable only from this Mac, and the token is")
    print("required. Press Ctrl-C to stop the server.")

    if open_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down.")
    finally:
        httpd.server_close()


def make_token() -> str:
    return secrets.token_urlsafe(32)
