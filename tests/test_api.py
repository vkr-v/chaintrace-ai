"""Integration tests: the API layer, persistence, reports and demo cases.

These exercise the same Router the HTTP servers use, so they cover the full
pipeline end to end without needing a live socket.
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import context  # noqa: F401

from app.api.router import Router, error_payload  # noqa: E402
from app.core.config import settings  # noqa: E402
from app.core.exceptions import (  # noqa: E402
    CaseNotFoundError,
    InvalidRequestError,
    InvalidWalletError,
    UnsupportedChainError,
)

WALLET_001 = context.DEMO_WALLETS["CASE-001"]
WALLET_005 = context.DEMO_WALLETS["CASE-005"]


class ApiTestCase(unittest.TestCase):
    """Shared router with a fresh database."""

    @classmethod
    def setUpClass(cls):
        context.fresh_database()
        cls.router = Router()

    def analyze(self, case_id, wallet, **extra):
        payload = {"case_id": case_id, "wallet": wallet, "chain": "ethereum"}
        payload.update(extra)
        status, response = self.router.analyze(payload)
        self.assertEqual(status, 200)
        return response


class TestHealthAndMetadata(ApiTestCase):
    def test_health(self):
        status, health = self.router.health()
        self.assertEqual(status, 200)
        self.assertEqual(health["status"], "ok")
        self.assertEqual(health["team"], "CIPHER NOVA")
        self.assertEqual(health["problem_statement"], "SIH26182")
        self.assertTrue(health["database"]["ok"])
        self.assertEqual(health["active_provider"]["name"], "mock")
        self.assertTrue(health["active_provider"]["is_synthetic"])
        self.assertFalse(health["vasp_registry"]["comprehensive"])

    def test_providers_endpoint_is_honest(self):
        _, data = self.router.providers()
        implementations = {p["provider"]: p["implementation"] for p in data["providers"]}
        self.assertEqual(implementations["mock"], "implemented")
        self.assertEqual(implementations["trm"], "adapter_skeleton")
        self.assertEqual(data["active_data_provider"], "mock")

    def test_demo_cases_labelled_synthetic(self):
        _, data = self.router.demo_cases()
        self.assertEqual(data["data_origin"], "DEMO_SYNTHETIC")
        self.assertIn("SYNTHETIC", data["warning"])
        self.assertEqual(len(data["cases"]), 5)

    def test_vasp_registry_endpoint(self):
        _, data = self.router.vasps()
        self.assertFalse(data["comprehensive"])
        self.assertGreaterEqual(data["vasp_count"], 5)

    def test_scoring_model_endpoint(self):
        _, data = self.router.scoring_model()
        self.assertFalse(data["attribution"]["is_probability"])
        self.assertFalse(data["risk"]["is_probability"])
        self.assertIn("not official", data["note"])

    def test_contract_documents_placeholder_auth(self):
        _, contract = self.router.contract()
        self.assertEqual(contract["authentication"]["status"], "PLACEHOLDER")
        self.assertFalse(contract["authentication"]["enforced"])
        paths = {e["path"] for e in contract["endpoints"]}
        self.assertIn("/api/v1/investigations/analyze", paths)


class TestAnalyzeEndpoint(ApiTestCase):
    def test_sahyog_contract_fields_present(self):
        response = self.analyze("CASE-001", WALLET_001)
        for field in (
            "case_id", "wallet", "chain", "nearest_vasp", "attribution_score",
            "attribution_strength", "risk_score", "risk_level", "path_distance",
            "alternatives", "evidence", "source_provenance",
        ):
            self.assertIn(field, response, f"missing SAHYOG field: {field}")

    def test_strong_direct_binance_case(self):
        response = self.analyze("CASE-001", WALLET_001)
        self.assertTrue(response["attribution_found"])
        self.assertEqual(response["nearest_vasp"], "Binance")
        self.assertEqual(response["attribution_strength"], "STRONG")
        self.assertEqual(response["path_distance"], 1)
        self.assertEqual(response["association_type"], "direct")
        self.assertGreater(response["attribution_score"], 70)

    def test_alternatives_are_returned_and_ranked_below_top(self):
        response = self.analyze("CASE-001", WALLET_001)
        self.assertGreaterEqual(len(response["alternatives"]), 1)
        top = response["attribution_score"]
        for alternative in response["alternatives"]:
            self.assertLessEqual(alternative["score"], top)
        ranking = response["vasp_ranking"]
        self.assertEqual(ranking[0]["rank"], 1)
        self.assertEqual([r["rank"] for r in ranking], list(range(1, len(ranking) + 1)))

    def test_no_attribution_case_does_not_invent_a_vasp(self):
        response = self.analyze("CASE-005", WALLET_005)
        self.assertFalse(response["attribution_found"])
        self.assertIsNone(response["nearest_vasp"])
        self.assertEqual(response["attribution_score"], 0.0)
        self.assertEqual(response["attribution_strength"], "NONE")
        self.assertEqual(response["vasp_ranking"], [])
        self.assertIn("NO_VASP_MATCH", response["attribution_reason"])

    def test_high_risk_case_scores_high(self):
        response = self.analyze("CASE-004", context.DEMO_WALLETS["CASE-004"])
        self.assertGreaterEqual(response["risk_score"], 55)
        self.assertIn(response["risk_level"], ("HIGH", "CRITICAL"))
        signals = {s["name"]: s for s in response["risk_detail"]["signals"]}
        self.assertGreater(signals["mixer_exposure"]["value"], 0)
        self.assertGreater(signals["sanctions_exposure"]["value"], 0)

    def test_ambiguous_case_is_flagged(self):
        response = self.analyze("CASE-003", context.DEMO_WALLETS["CASE-003"])
        self.assertGreaterEqual(len(response["vasp_ranking"]), 3)
        top_two = [r["score"] for r in response["vasp_ranking"][:2]]
        self.assertLess(abs(top_two[0] - top_two[1]), 8.0)
        self.assertIn("AMBIGUOUS", response["attribution_reason"])

    def test_never_claims_ownership(self):
        response = self.analyze("CASE-001", WALLET_001)
        self.assertFalse(response["ownership_claim"])
        self.assertEqual(response["result_type"], "INVESTIGATIVE_LEAD")
        self.assertIn("does not establish wallet ownership", response["disclaimer"])
        blob = json.dumps(response).lower()
        for forbidden in ("owns this wallet", "wallet definitely belongs",
                          "identified customer", "identified beneficial owner",
                          "% probability"):
            self.assertNotIn(forbidden, blob, f"forbidden phrasing present: {forbidden}")

    def test_synthetic_data_is_always_labelled(self):
        response = self.analyze("CASE-001", WALLET_001)
        self.assertTrue(response["provider"]["is_synthetic"])
        self.assertEqual(response["provider"]["data_origin"], "DEMO_SYNTHETIC")
        for provenance in response["source_provenance"]:
            self.assertEqual(provenance["data_origin"], "DEMO_SYNTHETIC")

    def test_evidence_and_provenance_populated(self):
        response = self.analyze("CASE-001", WALLET_001)
        self.assertGreater(len(response["evidence"]), 3)
        self.assertGreater(len(response["source_provenance"]), 0)
        for item in response["evidence"]:
            self.assertTrue(item["description"])
            self.assertIn(item["strength"],
                          ("STRONG", "MODERATE", "WEAK", "INFORMATIONAL"))

    def test_graph_and_timeline_present(self):
        response = self.analyze("CASE-001", WALLET_001)
        graph = response["graph"]
        self.assertGreater(graph["node_count"], 1)
        self.assertGreater(graph["edge_count"], 0)
        subject_nodes = [n for n in graph["nodes"] if n["is_subject"]]
        self.assertEqual(len(subject_nodes), 1)
        stamps = [item["timestamp"] for item in response["timeline"]]
        self.assertEqual(stamps, sorted(stamps))

    def test_audit_fields_present(self):
        response = self.analyze("CASE-001", WALLET_001)
        self.assertTrue(response["analysis_id"].startswith("ANL-"))
        self.assertTrue(response["requested_at"].endswith("Z"))
        self.assertTrue(response["completed_at"].endswith("Z"))
        self.assertIsInstance(response["duration_ms"], int)

    def test_max_hops_limits_reachable_vasps(self):
        deep = self.analyze("CASE-002", context.DEMO_WALLETS["CASE-002"], max_hops=3)
        shallow = self.analyze("CASE-002", context.DEMO_WALLETS["CASE-002"], max_hops=1)
        self.assertGreaterEqual(len(deep["vasp_ranking"]), len(shallow["vasp_ranking"]))

    def test_include_graph_false_omits_graph(self):
        _, response = self.router.analyze({
            "case_id": "CASE-001", "wallet": WALLET_001,
            "chain": "ethereum", "include_graph": False,
        })
        self.assertNotIn("graph", response)

    def test_deterministic_results_for_same_wallet(self):
        first = self.analyze("CASE-001", WALLET_001)
        second = self.analyze("CASE-001", WALLET_001)
        self.assertEqual(first["attribution_score"], second["attribution_score"])
        self.assertEqual(first["risk_score"], second["risk_score"])
        self.assertEqual(first["nearest_vasp"], second["nearest_vasp"])

    def test_arbitrary_valid_wallet_is_analysable(self):
        response = self.analyze("CASE-ADHOC", "0x" + "7" * 40)
        self.assertIn("attribution_found", response)
        self.assertIsInstance(response["risk_score"], float)


class TestErrorHandling(ApiTestCase):
    def test_invalid_wallet(self):
        with self.assertRaises(InvalidWalletError):
            self.router.analyze({"case_id": "CASE-X", "wallet": "0x123", "chain": "ethereum"})
        status, payload = error_payload(InvalidWalletError("bad"))
        self.assertEqual(status, 400)
        self.assertEqual(payload["error"]["code"], "INVALID_WALLET")

    def test_unsupported_chain(self):
        with self.assertRaises(UnsupportedChainError):
            self.router.analyze({"case_id": "CASE-X", "wallet": WALLET_001, "chain": "bitcoin"})

    def test_missing_and_bad_case_id(self):
        with self.assertRaises(InvalidRequestError):
            self.router.analyze({"wallet": WALLET_001, "chain": "ethereum"})
        with self.assertRaises(InvalidRequestError):
            self.router.analyze({"case_id": "a b", "wallet": WALLET_001})

    def test_unknown_field_rejected(self):
        with self.assertRaises(InvalidRequestError):
            self.router.analyze({"case_id": "CASE-X", "wallet": WALLET_001, "bogus": 1})

    def test_non_object_body_rejected(self):
        with self.assertRaises(InvalidRequestError):
            self.router.analyze(["not", "an", "object"])

    def test_unknown_case_returns_404(self):
        with self.assertRaises(CaseNotFoundError):
            self.router.get_case("NOPE-404")
        status, payload = error_payload(CaseNotFoundError("nope"))
        self.assertEqual(status, 404)
        self.assertEqual(payload["error"]["code"], "CASE_NOT_FOUND")

    def test_unknown_route_returns_404(self):
        status, payload = error_payload(self._capture(lambda: self.router.dispatch("GET", "/nope", {}, None)))
        self.assertEqual(status, 404)
        self.assertEqual(payload["error"]["code"], "NOT_FOUND")

    def test_empty_wallet_history_is_reported_not_crashed(self):
        import hashlib

        from app.providers.registry import get_mock_provider
        import asyncio

        provider = get_mock_provider()
        empty_wallet = None
        for i in range(400):
            candidate = "0x" + hashlib.sha256(str(i).encode()).hexdigest()[:40]
            result = asyncio.run(provider.get_transactions(candidate, "ethereum"))
            if result.state == "NO_DATA":
                empty_wallet = candidate
                break
        self.assertIsNotNone(empty_wallet)
        response = self.analyze("CASE-EMPTY", empty_wallet)
        self.assertFalse(response["attribution_found"])
        self.assertIn("NO_DATA", response["attribution_reason"])
        self.assertTrue(any("EMPTY_WALLET_HISTORY" in w for w in response["warnings"]))
        self.assertEqual(response["risk_score"], 0.0)

    @staticmethod
    def _capture(callable_):
        try:
            callable_()
        except Exception as exc:
            return exc
        raise AssertionError("expected an exception")


class TestPersistenceAndRetrieval(ApiTestCase):
    def test_case_is_stored_and_retrievable(self):
        self.analyze("CASE-STORE", WALLET_001)
        status, data = self.router.get_case("CASE-STORE")
        self.assertEqual(status, 200)
        self.assertEqual(data["result"]["case_id"], "CASE-STORE")
        self.assertGreaterEqual(len(data["history"]), 1)

    def test_recent_investigations_listed(self):
        self.analyze("CASE-RECENT", WALLET_001)
        _, data = self.router.recent_investigations(10)
        self.assertGreaterEqual(data["count"], 1)
        self.assertTrue(any(r["case_id"] == "CASE-RECENT" for r in data["recent"]))

    def test_audit_log_records_actions(self):
        self.analyze("CASE-AUDIT", WALLET_001)
        _, data = self.router.audit_log(50)
        actions = {entry["action"] for entry in data["entries"]}
        self.assertIn("ANALYZE_REQUEST", actions)
        self.assertIn("ANALYZE_COMPLETE", actions)

    def test_cache_clear_endpoint(self):
        status, data = self.router.clear_cache()
        self.assertEqual(status, 200)
        self.assertIn("cleared_entries", data)


class TestWalletEndpoint(ApiTestCase):
    def test_wallet_summary(self):
        status, data = self.router.wallet(WALLET_001)
        self.assertEqual(status, 200)
        self.assertEqual(data["wallet"], WALLET_001)
        self.assertTrue(data["valid"])
        self.assertGreater(data["transaction_count"], 0)
        self.assertGreater(data["distinct_counterparties"], 0)
        self.assertTrue(data["provider"]["is_synthetic"])

    def test_labelled_counterparties_surface_vasp_names(self):
        _, data = self.router.wallet(WALLET_001)
        labels = {c.get("label") for c in data["labelled_counterparties"]}
        self.assertTrue(any(label and "Binance" in label for label in labels))

    def test_invalid_wallet_rejected(self):
        with self.assertRaises(InvalidWalletError):
            self.router.wallet("0xnotanaddress")


class TestReports(ApiTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.router.analyze({"case_id": "CASE-RPT", "wallet": WALLET_001, "chain": "ethereum"})

    def test_json_report_structure(self):
        status, data = self.router.report("CASE-RPT", {"format": "json", "persist": True})
        self.assertEqual(status, 200)
        report = data["report"]
        self.assertEqual(report["report_type"], "CHAINTRACE_INVESTIGATION_REPORT")
        self.assertEqual(report["platform"]["team"], "CIPHER NOVA")
        self.assertEqual(report["case"]["case_id"], "CASE-RPT")
        for section in ("findings", "vasp_ranking", "evidence", "source_provenance",
                        "transaction_timeline", "risk_detail", "narrative"):
            self.assertIn(section, report)
        self.assertFalse(report["ownership_claim"])
        self.assertEqual(report["result_type"], "INVESTIGATIVE_LEAD")
        self.assertTrue(Path(data["saved_to"]).exists())

    def test_html_report_is_self_contained_and_escaped(self):
        _, data = self.router.report("CASE-RPT", {"format": "html", "persist": True})
        html = data["content"]
        self.assertTrue(html.lstrip().startswith("<!DOCTYPE html>"))
        self.assertIn("ChainTrace AI", html)
        self.assertIn("Association &ne; Ownership", html)
        self.assertIn("DEMO / SYNTHETIC DATA", html)
        self.assertIn("<style>", html)          # no external CSS dependency
        self.assertTrue(Path(data["saved_to"]).exists())

    def test_text_report(self):
        _, data = self.router.report("CASE-RPT", {"format": "text"})
        content = data["content"]
        self.assertIn("CHAINTRACE AI - INVESTIGATION REPORT", content)
        self.assertIn("DISCLAIMER:", content)

    def test_raw_html_endpoint(self):
        status, html = self.router.report_html_raw("CASE-RPT")
        self.assertEqual(status, 200)
        self.assertIn("<html", html)

    def test_pdf_report_is_a_valid_pdf(self):
        import re

        status, pdf_bytes = self.router.report_pdf_raw("CASE-RPT")
        self.assertEqual(status, 200)
        self.assertTrue(pdf_bytes.startswith(b"%PDF-1.4"))
        self.assertTrue(pdf_bytes.rstrip().endswith(b"%%EOF"))
        self.assertGreater(len(pdf_bytes), 5000)

        # The xref table must sit exactly at startxref and every declared object
        # offset must resolve to a real object header, or readers reject the file.
        offset = int(re.search(rb"startxref\s+(\d+)", pdf_bytes).group(1))
        self.assertEqual(pdf_bytes[offset:offset + 4], b"xref")
        rows = pdf_bytes[offset:].split(b"trailer")[0].split(b"\n")
        declared = int(rows[1].split()[1])
        verified = sum(
            1 for row in rows[2:2 + declared]
            if row.endswith(b"n ")
            and re.match(rb"\d+ 0 obj", pdf_bytes[int(row.split()[0]):][:20])
        )
        self.assertEqual(verified, declared - 1)
        self.assertGreaterEqual(pdf_bytes.count(b"/Type /Page "), 1)

    def test_pdf_via_report_endpoint(self):
        import base64

        status, data = self.router.report("CASE-RPT", {"format": "pdf", "persist": True})
        self.assertEqual(status, 200)
        self.assertEqual(data["format"], "pdf")
        self.assertEqual(data["content_type"], "application/pdf")
        self.assertEqual(data["encoding"], "base64")
        decoded = base64.b64decode(data["content_base64"])
        self.assertEqual(len(decoded), data["size_bytes"])
        self.assertTrue(decoded.startswith(b"%PDF"))
        self.assertTrue(Path(data["saved_to"]).exists())

    def test_pdf_generated_for_every_demo_case(self):
        """Including CASE-005, where there is no attribution to report."""
        _, demo = self.router.demo_cases()
        for case in demo["cases"]:
            with self.subTest(case=case["case_id"]):
                self.router.analyze({
                    "case_id": case["case_id"], "wallet": case["wallet"],
                    "chain": case["chain"],
                })
                _, pdf_bytes = self.router.report_pdf_raw(case["case_id"])
                self.assertTrue(pdf_bytes.startswith(b"%PDF"))
                self.assertGreater(len(pdf_bytes), 3000)

    def test_pdf_for_unknown_case_is_404(self):
        with self.assertRaises(CaseNotFoundError):
            self.router.report_pdf_raw("CASE-NO-PDF-999")

    def test_unsupported_format_rejected(self):
        with self.assertRaises(InvalidRequestError):
            self.router.report("CASE-RPT", {"format": "docx"})

    def test_report_for_unknown_case_requires_wallet(self):
        with self.assertRaises(CaseNotFoundError):
            self.router.report("CASE-UNKNOWN-RPT", {"format": "json"})

    def test_report_can_analyse_on_demand(self):
        status, data = self.router.report(
            "CASE-ONDEMAND", {"format": "json", "wallet": WALLET_001, "persist": False}
        )
        self.assertEqual(status, 200)
        self.assertEqual(data["report"]["case"]["case_id"], "CASE-ONDEMAND")


class TestDispatchRouting(ApiTestCase):
    def test_get_routes(self):
        for path in (
            "/health", "/api/v1/health", "/api/v1/providers", "/api/v1/demo/cases",
            "/api/v1/vasps", "/api/v1/scoring", "/api/v1/contract", "/api/v1/audit",
            "/api/v1/investigations",
        ):
            with self.subTest(path=path):
                status, _ = self.router.dispatch("GET", path, {}, None)
                self.assertEqual(status, 200)

    def test_post_analyze_route(self):
        status, response = self.router.dispatch(
            "POST", "/api/v1/investigations/analyze", {},
            {"case_id": "CASE-DISPATCH", "wallet": WALLET_001, "chain": "ethereum"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(response["case_id"], "CASE-DISPATCH")

    def test_wallet_route_with_query_chain(self):
        status, data = self.router.dispatch(
            "GET", f"/api/v1/wallet/{WALLET_001}", {"chain": "eth"}, None
        )
        self.assertEqual(status, 200)
        self.assertEqual(data["chain"], "ethereum")

    def test_trailing_slash_tolerated(self):
        status, _ = self.router.dispatch("GET", "/health/", {}, None)
        self.assertEqual(status, 200)


class TestAllDemoCasesRun(ApiTestCase):
    def test_every_demo_case_produces_a_valid_result(self):
        _, demo = self.router.demo_cases()
        for case in demo["cases"]:
            with self.subTest(case=case["case_id"]):
                response = self.analyze(case["case_id"], case["wallet"])
                self.assertEqual(response["case_id"], case["case_id"])
                self.assertIsInstance(response["attribution_score"], float)
                self.assertIsInstance(response["risk_score"], float)
                self.assertLessEqual(response["attribution_score"], 100.0)
                self.assertLessEqual(response["risk_score"], 100.0)
                self.assertFalse(response["ownership_claim"])
                self.assertIn(response["risk_level"],
                              ("CRITICAL", "HIGH", "MEDIUM", "LOW", "MINIMAL"))
                # Reports must render for every case, including the no-match case.
                _, report = self.router.report(case["case_id"], {"format": "html", "persist": False})
                self.assertIn("<html", report["content"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
