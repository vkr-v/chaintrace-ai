"""Framework-independent route handlers.

Each handler takes plain Python inputs and returns ``(status_code, payload)``.
Two servers reuse this router:
  * backend/main.py            - stdlib http.server (zero dependencies)
  * app/api/fastapi_app.py     - FastAPI wrapper (used when FastAPI is installed)

This keeps the API contract identical regardless of how the app is served.
"""

from __future__ import annotations

import asyncio
from typing import Any, Dict, Optional, Tuple

from ..core.config import settings
from ..core.exceptions import CaseNotFoundError, ChainTraceError
from ..core.logging_config import get_logger
from ..db import database
from ..db.repositories import AuditRepository, CacheRepository, InvestigationRepository
from ..engines.risk_engine import RiskEngine
from ..engines.scoring_engine import ScoringEngine
from ..providers.errors import ALL_CLASSES as ERROR_CLASSES
from ..providers.registry import (
    get_data_provider,
    get_intelligence_provider,
    get_mock_provider,
    provider_status_report,
)
from ..schemas.requests import AnalyzeRequest, ReportRequest
from ..schemas.responses import SAHYOG_CONTRACT, error_response
from ..services.attribution_service import AttributionService, get_vasp_engine
from ..services.report_service import ReportService
from ..services.wallet_service import WalletService
from ..utils.formatting import utc_now_iso

log = get_logger("api.router")

Response = Tuple[int, Dict[str, Any]]


class Router:
    """Holds the service singletons and implements every endpoint."""

    def __init__(self) -> None:
        database.init_db()
        self.attribution = AttributionService()
        self.wallets = WalletService()
        self.reports = ReportService()
        self.investigations = InvestigationRepository()
        self.audit = AuditRepository()
        self.cache = CacheRepository()

    # ------------------------------------------------------------- health -----
    def health(self) -> Response:
        db_error = database.healthcheck()
        provider = get_data_provider()
        intelligence = get_intelligence_provider()
        registry = get_vasp_engine().registry_summary()
        live_data = provider.data_origin == "LIVE_PROVIDER"
        return 200, {
            "status": "ok" if db_error is None else "degraded",
            "platform": settings.APP_NAME,
            "team": settings.TEAM_NAME,
            "problem_statement": settings.PROBLEM_STATEMENT,
            "version": settings.VERSION,
            "environment": settings.APP_ENV,
            "timestamp": utc_now_iso(),
            "database": {"ok": db_error is None, "error": db_error, "path": str(database.database_path())},
            "active_provider": {
                "name": provider.name,
                "data_origin": provider.data_origin,
                "configured": provider.is_configured(),
                "is_synthetic": provider.data_origin != "LIVE_PROVIDER",
            },
            "intelligence_provider": {
                "name": intelligence.name if intelligence else None,
                "configured": intelligence is not None,
                "requires_api_key": intelligence.requires_api_key if intelligence else None,
            },
            # A single flag the dashboard can trust: live mode needs BOTH real
            # transactions and a real address registry. Either half missing makes
            # the result a demo, and we say so.
            "live_mode": {
                "enabled": bool(live_data and registry["is_live"]),
                "blockchain_data": "LIVE" if live_data else "SYNTHETIC",
                "address_registry": registry["data_origin"],
                "realtime_attribution": intelligence is not None,
            },
            "configured_chains": ["ethereum"],
            "stored_investigations": self.investigations.count(),
            "vasp_registry": {
                "vasp_count": registry["vasp_count"],
                "indexed_addresses": registry["indexed_addresses"],
                "data_origin": registry["data_origin"],
                "is_live": registry["is_live"],
                "comprehensive": False,
            },
            "disclaimer": settings.DISCLAIMER,
        }

    def providers(self) -> Response:
        intelligence = get_intelligence_provider()
        return 200, {
            "active_data_provider": get_data_provider().name,
            "intelligence_provider": settings.INTELLIGENCE_PROVIDER,
            "intelligence_provider_active": intelligence.name if intelligence else None,
            "providers": provider_status_report(),
            "retry_policy": {
                "max_retries": settings.PROVIDER_MAX_RETRIES,
                "base_delay_seconds": settings.PROVIDER_RETRY_BASE_DELAY,
                "max_delay_seconds": settings.PROVIDER_RETRY_MAX_DELAY,
                "timeout_seconds": settings.PROVIDER_TIMEOUT_SECONDS,
                "retried_classes": ["RATE_LIMIT", "SERVER", "TIMEOUT", "NETWORK"],
                "never_retried_classes": ["AUTH", "MALFORMED", "EMPTY", "NOT_FOUND"],
            },
            "fallback": {
                "chain": settings.PROVIDER_FALLBACK_CHAIN or None,
                "mock_fallback_enabled": settings.FALLBACK_TO_MOCK,
            },
            "error_classes": [
                {"code": c.code, "retryable": c.retryable,
                 "permanent": c.permanent, "description": c.description}
                for c in ERROR_CLASSES
            ],
            "note": (
                "'implementation' states: implemented = working; "
                "implemented_not_verified = code present, not validated against a live "
                "account; adapter_skeleton = interface only, returns NOT_SUPPORTED. "
                "'free_tier' marks providers usable with no paid contract."
            ),
        }

    # -------------------------------------------------------- investigations --
    def analyze(self, payload: Optional[Dict[str, Any]]) -> Response:
        request = AnalyzeRequest.parse(payload)
        self.audit.log("ANALYZE_REQUEST", request.case_id, request.wallet,
                       f"chain={request.chain} max_hops={request.max_hops}")
        case = _run(
            self.attribution.analyze(
                case_id=request.case_id,
                wallet=request.wallet,
                chain=request.chain,
                max_hops=request.max_hops,
                use_cache=request.use_cache,
            )
        )
        response = self.attribution.to_sahyog_response(case, include_graph=request.include_graph)
        try:
            self.investigations.save(response)
        except Exception as exc:  # pragma: no cover - persistence must not break the API
            log.warning("Failed to persist investigation: %s", exc)
            response.setdefault("warnings", []).append(f"Result not persisted: {exc}")
        self.audit.log("ANALYZE_COMPLETE", request.case_id, request.wallet,
                       f"nearest={response.get('nearest_vasp')} score={response.get('attribution_score')}")
        return 200, response

    def get_case(self, case_id: str) -> Response:
        stored = self.investigations.latest_for_case(case_id)
        if stored is None:
            raise CaseNotFoundError(
                f"No stored analysis found for case '{case_id}'.",
                {"hint": "POST /api/v1/investigations/analyze first."},
            )
        return 200, {
            "case_id": case_id,
            "result": stored,
            "history": self.investigations.history_for_case(case_id),
        }

    def recent_investigations(self, limit: int = 25) -> Response:
        return 200, {"count": self.investigations.count(), "recent": self.investigations.recent(limit)}

    # ---------------------------------------------------------------- wallet --
    def wallet(self, wallet: str, chain: str = "ethereum") -> Response:
        return 200, _run(self.wallets.summary(wallet, chain))

    # ---------------------------------------------------------------- report --
    def report(self, case_id: str, payload: Optional[Dict[str, Any]]) -> Response:
        request = ReportRequest.parse(payload)
        stored = self.investigations.latest_for_case(case_id)
        if stored is None:
            if request.wallet is None:
                raise CaseNotFoundError(
                    f"No stored analysis for case '{case_id}'.",
                    {"hint": "Run the analysis first, or pass 'wallet' to analyse on demand."},
                )
            case = _run(
                self.attribution.analyze(
                    case_id=case_id, wallet=request.wallet, chain=request.chain
                )
            )
            stored = self.attribution.to_sahyog_response(case)
            try:
                self.investigations.save(stored)
            except Exception as exc:  # pragma: no cover
                log.warning("Failed to persist on-demand analysis: %s", exc)

        self.audit.log("REPORT_GENERATED", case_id, stored.get("wallet"), f"format={request.format}")

        if request.format == "pdf":
            # Base64 so the PDF can travel through the JSON contract unchanged.
            import base64

            pdf_bytes = self.reports.build_pdf(stored)
            path = self.reports.write_pdf(stored) if request.persist else None
            return 200, {
                "case_id": case_id,
                "format": "pdf",
                "content_type": "application/pdf",
                "encoding": "base64",
                "size_bytes": len(pdf_bytes),
                "content_base64": base64.b64encode(pdf_bytes).decode("ascii"),
                "saved_to": str(path) if path else None,
                "download_url": f"/api/v1/reports/{case_id}/pdf",
            }
        if request.format == "html":
            html_text = self.reports.build_html(stored)
            path = self.reports.write_html(stored) if request.persist else None
            return 200, {
                "case_id": case_id,
                "format": "html",
                "content_type": "text/html",
                "content": html_text,
                "saved_to": str(path) if path else None,
            }
        if request.format == "text":
            return 200, {
                "case_id": case_id,
                "format": "text",
                "content_type": "text/plain",
                "content": self.reports.build_text(stored),
            }
        report = self.reports.build_json(stored)
        path = self.reports.write_json(stored) if request.persist else None
        return 200, {
            "case_id": case_id,
            "format": "json",
            "content_type": "application/json",
            "report": report,
            "saved_to": str(path) if path else None,
        }

    def report_pdf_raw(self, case_id: str) -> Tuple[int, bytes]:
        """Raw PDF bytes for direct download."""
        stored = self.investigations.latest_for_case(case_id)
        if stored is None:
            raise CaseNotFoundError(f"No stored analysis for case '{case_id}'.")
        self.audit.log("REPORT_GENERATED", case_id, stored.get("wallet"), "format=pdf")
        return 200, self.reports.build_pdf(stored)

    def report_html_raw(self, case_id: str) -> Tuple[int, str]:
        """Returns raw HTML (for direct browser viewing / printing to PDF)."""
        stored = self.investigations.latest_for_case(case_id)
        if stored is None:
            raise CaseNotFoundError(f"No stored analysis for case '{case_id}'.")
        return 200, self.reports.build_html(stored)

    # ------------------------------------------------------------------ meta --
    def demo_cases(self) -> Response:
        mock = get_mock_provider()
        return 200, {
            "data_origin": "DEMO_SYNTHETIC",
            "warning": (
                "All demo cases use SYNTHETIC data generated by MockProvider. "
                "No address or transaction corresponds to real blockchain activity."
            ),
            "cases": mock.demo_cases(),
        }

    def vasps(self) -> Response:
        return 200, get_vasp_engine().registry_summary()

    def scoring_model(self) -> Response:
        return 200, {
            "attribution": ScoringEngine().explain(),
            "risk": RiskEngine().explain(),
            "note": (
                "Weights are prototype values configurable via .env; they are not official "
                "SIH weights and are not statistically calibrated."
            ),
        }

    def contract(self) -> Response:
        return 200, SAHYOG_CONTRACT

    def audit_log(self, limit: int = 50) -> Response:
        return 200, {"entries": self.audit.recent(limit)}

    def clear_cache(self) -> Response:
        removed = self.cache.clear()
        self.audit.log("CACHE_CLEARED", detail=f"removed={removed}")
        return 200, {"cleared_entries": removed}

    # ------------------------------------------------------------ dispatch ----
    def dispatch(
        self,
        method: str,
        path: str,
        query: Dict[str, str],
        body: Optional[Dict[str, Any]],
    ) -> Response:
        """Route a request. Raises ChainTraceError subclasses on failure."""
        method = method.upper()
        path = "/" + path.strip("/") if path.strip("/") else "/"

        if method == "GET":
            if path in ("/health", "/api/v1/health"):
                return self.health()
            if path == "/api/v1/providers":
                return self.providers()
            if path == "/api/v1/demo/cases":
                return self.demo_cases()
            if path == "/api/v1/vasps":
                return self.vasps()
            if path == "/api/v1/scoring":
                return self.scoring_model()
            if path == "/api/v1/contract":
                return self.contract()
            if path == "/api/v1/audit":
                return self.audit_log(_int(query.get("limit"), 50))
            if path == "/api/v1/investigations":
                return self.recent_investigations(_int(query.get("limit"), 25))
            if path.startswith("/api/v1/investigations/"):
                return self.get_case(path.rsplit("/", 1)[-1])
            if path.startswith("/api/v1/wallet/"):
                return self.wallet(path.rsplit("/", 1)[-1], query.get("chain", "ethereum"))

        if method == "POST":
            if path == "/api/v1/investigations/analyze":
                return self.analyze(body)
            if path.startswith("/api/v1/reports/"):
                return self.report(path.rsplit("/", 1)[-1], body)
            if path == "/api/v1/cache/clear":
                return self.clear_cache()

        raise ChainTraceError(f"No route for {method} {path}", {"code": "NOT_FOUND"})


def _int(value: Optional[str], default: int) -> int:
    try:
        return int(value) if value is not None else default
    except (TypeError, ValueError):
        return default


def _run(coro):
    """Run a coroutine from synchronous code, safely outside an event loop."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    # Already inside a loop (e.g. FastAPI): run in a dedicated loop on a thread.
    import concurrent.futures

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


def error_payload(exc: Exception) -> Tuple[int, Dict[str, Any]]:
    if isinstance(exc, ChainTraceError):
        status = exc.status_code if exc.status_code >= 400 else 400
        code = exc.details.get("code", exc.code) if isinstance(exc.details, dict) else exc.code
        if code == "NOT_FOUND":
            status = 404
        return status, error_response(code, exc.message, exc.details)
    log.exception("Unhandled error: %s", exc)
    return 500, error_response("INTERNAL_ERROR", f"Unexpected server error: {exc}")


_router: Optional[Router] = None


def get_router() -> Router:
    global _router
    if _router is None:
        _router = Router()
    return _router
