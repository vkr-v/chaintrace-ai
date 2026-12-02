"""Live HTTP smoke test against the dependency-free stdlib server.

Starts ``backend/main.py --stdlib`` on an ephemeral port in a subprocess, then
exercises the real HTTP surface (JSON API + static dashboard assets) with
urllib. This verifies the wire contract, not just the internal router.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import context  # noqa: F401

PROJECT_ROOT = context.PROJECT_ROOT
BACKEND_MAIN = PROJECT_ROOT / "backend" / "main.py"
WALLET_001 = context.DEMO_WALLETS["CASE-001"]


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def get(url: str, timeout: float = 20.0):
    with urllib.request.urlopen(url, timeout=timeout) as response:
        return response.status, response.read().decode("utf-8"), response.headers


def post_json(url: str, payload: dict, timeout: float = 30.0):
    body = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        url, data=body, headers={"Content-Type": "application/json"}, method="POST"
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


class TestLiveServer(unittest.TestCase):
    process = None
    base = ""

    @classmethod
    def setUpClass(cls):
        cls.port = free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"
        db_path = Path(tempfile.gettempdir()) / "chaintrace_http_test.db"
        if db_path.exists():
            db_path.unlink()
        env = dict(os.environ)
        env.update({
            "PROVIDER": "mock",
            "INTELLIGENCE_PROVIDER": "none",
            "DATABASE_URL": f"sqlite:///{db_path}",
            "APP_ENV": "test",
            "PYTHONUNBUFFERED": "1",
        })
        cls.process = subprocess.Popen(
            [sys.executable, str(BACKEND_MAIN), "--stdlib",
             "--host", "127.0.0.1", "--port", str(cls.port)],
            cwd=str(PROJECT_ROOT), env=env,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        )
        deadline = time.time() + 30
        while time.time() < deadline:
            if cls.process.poll() is not None:
                output = cls.process.stdout.read() if cls.process.stdout else ""
                raise RuntimeError(f"server exited early:\n{output}")
            try:
                status, _, _ = get(f"{cls.base}/health", timeout=2.0)
                if status == 200:
                    return
            except Exception:
                time.sleep(0.3)
        raise RuntimeError("server did not become ready in time")

    @classmethod
    def tearDownClass(cls):
        if cls.process and cls.process.poll() is None:
            cls.process.terminate()
            try:
                cls.process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                cls.process.kill()

    # ------------------------------------------------------------------ tests
    def test_health_over_http(self):
        status, body, headers = get(f"{self.base}/health")
        self.assertEqual(status, 200)
        self.assertIn("application/json", headers.get("Content-Type", ""))
        health = json.loads(body)
        self.assertEqual(health["status"], "ok")
        self.assertEqual(health["team"], "CIPHER NOVA")

    def test_dashboard_assets_served(self):
        for path, marker in (
            ("/", "ChainTrace AI"),
            ("/index.html", "SAHYOG Case Intake"),
            ("/app.js", "investigations/analyze"),
            ("/styles.css", "--accent"),
        ):
            with self.subTest(path=path):
                status, body, _ = get(self.base + path)
                self.assertEqual(status, 200)
                self.assertIn(marker, body)

    def test_cors_headers_present(self):
        _, _, headers = get(f"{self.base}/health")
        self.assertEqual(headers.get("Access-Control-Allow-Origin"), "*")

    def test_analyze_over_http(self):
        status, response = post_json(
            f"{self.base}/api/v1/investigations/analyze",
            {"case_id": "CASE-HTTP", "wallet": WALLET_001, "chain": "ethereum"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(response["nearest_vasp"], "Binance")
        self.assertTrue(response["attribution_found"])
        self.assertFalse(response["ownership_claim"])

    def test_get_case_after_analyze(self):
        post_json(f"{self.base}/api/v1/investigations/analyze",
                  {"case_id": "CASE-HTTP2", "wallet": WALLET_001, "chain": "ethereum"})
        status, body, _ = get(f"{self.base}/api/v1/investigations/CASE-HTTP2")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["result"]["case_id"], "CASE-HTTP2")

    def test_metadata_endpoints_over_http(self):
        for path in ("/api/v1/demo/cases", "/api/v1/providers", "/api/v1/vasps",
                     "/api/v1/scoring", "/api/v1/contract", "/api/v1/audit",
                     "/api/v1/investigations"):
            with self.subTest(path=path):
                status, body, _ = get(self.base + path)
                self.assertEqual(status, 200)
                json.loads(body)

    def test_wallet_endpoint_over_http(self):
        status, body, _ = get(f"{self.base}/api/v1/wallet/{WALLET_001}?chain=ethereum")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["wallet"], WALLET_001)

    def test_html_report_over_http(self):
        post_json(f"{self.base}/api/v1/investigations/analyze",
                  {"case_id": "CASE-HTTP3", "wallet": WALLET_001, "chain": "ethereum"})
        status, body, headers = get(f"{self.base}/api/v1/reports/CASE-HTTP3/html")
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers.get("Content-Type", ""))
        self.assertIn("<html", body)

    def test_pdf_download_over_http(self):
        post_json(f"{self.base}/api/v1/investigations/analyze",
                  {"case_id": "CASE-PDF", "wallet": WALLET_001, "chain": "ethereum"})
        request = urllib.request.Request(f"{self.base}/api/v1/reports/CASE-PDF/pdf")
        with urllib.request.urlopen(request, timeout=30) as response:
            body = response.read()
            headers = response.headers
            self.assertEqual(response.status, 200)
        self.assertEqual(headers.get("Content-Type"), "application/pdf")
        self.assertIn("attachment", headers.get("Content-Disposition", ""))
        self.assertIn(".pdf", headers.get("Content-Disposition", ""))
        self.assertTrue(body.startswith(b"%PDF"))
        self.assertTrue(body.rstrip().endswith(b"%%EOF"))
        self.assertEqual(int(headers.get("Content-Length")), len(body))

    def test_report_post_over_http(self):
        post_json(f"{self.base}/api/v1/investigations/analyze",
                  {"case_id": "CASE-HTTP4", "wallet": WALLET_001, "chain": "ethereum"})
        status, response = post_json(f"{self.base}/api/v1/reports/CASE-HTTP4",
                                     {"format": "json", "persist": False})
        self.assertEqual(status, 200)
        self.assertEqual(response["report"]["case"]["case_id"], "CASE-HTTP4")

    def test_http_error_codes(self):
        status, payload = post_json(f"{self.base}/api/v1/investigations/analyze",
                                    {"case_id": "CASE-BAD", "wallet": "0x123"})
        self.assertEqual(status, 400)
        self.assertEqual(payload["error"]["code"], "INVALID_WALLET")

        status, payload = post_json(f"{self.base}/api/v1/investigations/analyze",
                                    {"case_id": "CASE-BAD", "wallet": WALLET_001,
                                     "chain": "bitcoin"})
        self.assertEqual(status, 400)
        self.assertEqual(payload["error"]["code"], "UNSUPPORTED_CHAIN")

        try:
            get(f"{self.base}/api/v1/investigations/NOPE-404")
            self.fail("expected 404")
        except urllib.error.HTTPError as exc:
            self.assertEqual(exc.code, 404)

        try:
            get(f"{self.base}/api/v1/does-not-exist")
            self.fail("expected 404")
        except urllib.error.HTTPError as exc:
            self.assertEqual(exc.code, 404)


if __name__ == "__main__":
    unittest.main(verbosity=2)
