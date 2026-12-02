#!/usr/bin/env python3
"""ChainTrace AI backend entry point.

Runs with ZERO external dependencies using Python's stdlib http.server.
If FastAPI + uvicorn are installed, it uses them instead (same API contract).

    python3 backend/main.py                 # auto-detect (FastAPI if available)
    python3 backend/main.py --stdlib        # force the dependency-free server
    python3 backend/main.py --port 8080

Endpoints (identical in both modes):
    GET  /                                  dashboard (frontend/index.html)
    GET  /health
    POST /api/v1/investigations/analyze
    GET  /api/v1/investigations/{case_id}
    GET  /api/v1/wallet/{wallet}
    POST /api/v1/reports/{case_id}
    GET  /api/v1/reports/{case_id}/html
    GET  /api/v1/reports/{case_id}/pdf
    GET  /api/v1/demo/cases | /api/v1/providers | /api/v1/vasps
    GET  /api/v1/scoring | /api/v1/contract | /api/v1/audit
"""

from __future__ import annotations

import argparse
import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Optional, Tuple
from urllib.parse import parse_qs, urlparse

# Make ``app`` importable when this file is executed directly.
BACKEND_DIR = Path(__file__).resolve().parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import FRONTEND_DIR, settings  # noqa: E402
from app.core.logging_config import get_logger, setup_logging  # noqa: E402
from app.db import database  # noqa: E402
from app.api.router import error_payload, get_router  # noqa: E402
from app.schemas.responses import error_response  # noqa: E402

log = get_logger("server")

STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "application/javascript; charset=utf-8"),
    "/styles.css": ("styles.css", "text/css; charset=utf-8"),
}


class ChainTraceHandler(BaseHTTPRequestHandler):
    server_version = f"ChainTraceAI/{settings.VERSION}"
    protocol_version = "HTTP/1.1"

    # ------------------------------------------------------------- plumbing --
    def log_message(self, fmt: str, *args: Any) -> None:  # noqa: A003
        log.info("%s - %s", self.address_string(), fmt % args)

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _send_json(self, status: int, payload: Dict[str, Any]) -> None:
        body = json.dumps(payload, default=str).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8")

    def _read_body(self) -> Optional[Dict[str, Any]]:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return None
        raw = self.rfile.read(length)
        if not raw:
            return None
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            raise ValueError("Request body must be valid UTF-8 JSON.")
        return parsed if isinstance(parsed, dict) else None

    @staticmethod
    def _static(path: str) -> Optional[Tuple[bytes, str]]:
        entry = STATIC_FILES.get(path)
        if entry is None:
            return None
        filename, content_type = entry
        file_path = FRONTEND_DIR / filename
        if not file_path.exists():
            return None
        return file_path.read_bytes(), content_type

    # -------------------------------------------------------------- methods --
    def do_OPTIONS(self) -> None:  # noqa: N802
        self._send(204, b"", "text/plain")

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        query = {k: v[0] for k, v in parse_qs(parsed.query).items()}

        static = self._static(path)
        if static is not None:
            body, content_type = static
            self._send(200, body, content_type)
            return

        # Raw PDF download.
        if path.startswith("/api/v1/reports/") and path.endswith("/pdf"):
            case_id = path[len("/api/v1/reports/") : -len("/pdf")]
            try:
                _, pdf_bytes = get_router().report_pdf_raw(case_id)
                self.send_response(200)
                self.send_header("Content-Type", "application/pdf")
                self.send_header(
                    "Content-Disposition",
                    f'attachment; filename="{case_id}_chaintrace_report.pdf"',
                )
                self.send_header("Content-Length", str(len(pdf_bytes)))
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(pdf_bytes)
            except Exception as exc:
                status, payload = error_payload(exc)
                self._send_json(status, payload)
            return

        # Raw HTML report for browser viewing / print-to-PDF.
        if path.startswith("/api/v1/reports/") and path.endswith("/html"):
            case_id = path[len("/api/v1/reports/") : -len("/html")]
            try:
                _, html_text = get_router().report_html_raw(case_id)
                self._send(200, html_text.encode("utf-8"), "text/html; charset=utf-8")
            except Exception as exc:
                status, payload = error_payload(exc)
                self._send_json(status, payload)
            return

        try:
            status, payload = get_router().dispatch("GET", path, query, None)
        except Exception as exc:
            status, payload = error_payload(exc)
        self._send_json(status, payload)

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        query = {k: v[0] for k, v in parse_qs(parsed.query).items()}
        try:
            body = self._read_body()
        except ValueError as exc:
            self._send_json(400, error_response("INVALID_REQUEST", str(exc)))
            return
        try:
            status, payload = get_router().dispatch("POST", parsed.path, query, body)
        except Exception as exc:
            status, payload = error_payload(exc)
        self._send_json(status, payload)

    def do_HEAD(self) -> None:  # noqa: N802
        self.do_GET()


def run_stdlib(host: str, port: int) -> None:
    setup_logging()
    database.init_db()
    get_router()
    server = ThreadingHTTPServer((host, port), ChainTraceHandler)
    _banner(host, port, "stdlib http.server (no external dependencies)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        log.info("Shutting down.")
    finally:
        server.server_close()


def run_fastapi(host: str, port: int, reload: bool = False) -> bool:
    try:
        import uvicorn  # noqa: F401
        import fastapi  # noqa: F401
    except ImportError:
        return False
    _banner(host, port, "FastAPI + uvicorn")
    import uvicorn as _uvicorn

    _uvicorn.run(
        "app.api.fastapi_app:app",
        host=host,
        port=port,
        reload=reload,
        log_level="info",
        app_dir=str(BACKEND_DIR),
    )
    return True


def _banner(host: str, port: int, mode: str) -> None:
    provider = settings.PROVIDER
    synthetic = provider == "mock"
    line = "=" * 74
    banner = "\n".join([
        line,
        f"  {settings.APP_NAME}  v{settings.VERSION}   |  Team {settings.TEAM_NAME}",
        f"  {settings.PROBLEM_STATEMENT} - VASP attribution through blockchain intelligence",
        line,
        f"  Server mode : {mode}",
        f"  Provider    : {provider}"
        + ("   [DEMO / SYNTHETIC DATA]" if synthetic else "   [LIVE]"),
        f"  Database    : {database.database_path()}",
        f"  Dashboard   : http://{host}:{port}/",
        f"  Health      : http://{host}:{port}/health",
        f"  Demo cases  : http://{host}:{port}/api/v1/demo/cases",
        "  Reminder    : Association is NOT ownership. Results are investigative leads.",
        line,
    ])
    # flush explicitly: stdout is block-buffered when piped or redirected.
    print(banner, flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="ChainTrace AI backend")
    parser.add_argument("--host", default=settings.HOST)
    parser.add_argument("--port", type=int, default=settings.PORT)
    parser.add_argument("--stdlib", action="store_true", help="force the dependency-free server")
    parser.add_argument("--reload", action="store_true", help="uvicorn autoreload (FastAPI mode)")
    args = parser.parse_args()

    if not args.stdlib and run_fastapi(args.host, args.port, args.reload):
        return
    run_stdlib(args.host, args.port)


if __name__ == "__main__":
    main()
