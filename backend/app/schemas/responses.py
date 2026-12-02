"""Response contract helpers and the documented SAHYOG API schema."""

from __future__ import annotations

from typing import Any, Dict

from ..core.config import settings
from ..utils.formatting import utc_now_iso


def error_response(code: str, message: str, details: Dict[str, Any] | None = None) -> Dict[str, Any]:
    return {
        "success": False,
        "error": {"code": code, "message": message, "details": details or {}},
        "timestamp": utc_now_iso(),
        "platform": settings.APP_NAME,
    }


def envelope(data: Dict[str, Any]) -> Dict[str, Any]:
    """Wrap a payload with audit metadata (SAHYOG-compatible envelope)."""
    return {
        "success": True,
        "timestamp": utc_now_iso(),
        "platform": {
            "name": settings.APP_NAME,
            "team": settings.TEAM_NAME,
            "problem_statement": settings.PROBLEM_STATEMENT,
            "version": settings.VERSION,
        },
        "data": data,
    }


#: Documented request/response contract, served at /api/v1/contract.
SAHYOG_CONTRACT: Dict[str, Any] = {
    "note": (
        "ChainTrace AI implements a SAHYOG-COMPATIBLE contract. The real internal SAHYOG "
        "API specification is not public; this contract is our documented proposal and can "
        "be adapted once official documentation is provided."
    ),
    "authentication": {
        "status": "PLACEHOLDER",
        "scheme": "Bearer token in the Authorization header",
        "enforced": False,
        "note": (
            "Authentication is a documented placeholder in the prototype. Set "
            "API_AUTH_TOKEN and enable enforcement before any deployment."
        ),
    },
    "endpoints": [
        {
            "method": "POST",
            "path": "/api/v1/investigations/analyze",
            "description": "Analyse a suspect wallet and return the nearest VASP association.",
            "request": {
                "case_id": "CASE-001",
                "wallet": "0xa1000000000000000000000000000000000000c1",
                "chain": "ethereum",
                "max_hops": 3,
            },
            "response": {
                "case_id": "CASE-001",
                "wallet": "0xa1000000000000000000000000000000000000c1",
                "chain": "ethereum",
                "nearest_vasp": "Binance",
                "attribution_score": 91.0,
                "attribution_strength": "STRONG",
                "risk_score": 68.0,
                "risk_level": "HIGH",
                "path_distance": 1,
                "alternatives": [{"vasp": "Coinbase", "score": 21.0}],
                "evidence": ["<evidence objects>"],
                "source_provenance": ["<provenance objects>"],
                "result_type": "INVESTIGATIVE_LEAD",
                "ownership_claim": False,
                "disclaimer": settings.DISCLAIMER,
            },
        },
        {
            "method": "GET",
            "path": "/api/v1/investigations/{case_id}",
            "description": "Retrieve the most recent stored analysis for a case.",
        },
        {
            "method": "GET",
            "path": "/api/v1/wallet/{wallet}",
            "description": "Wallet validation and activity summary (no full attribution run).",
        },
        {
            "method": "POST",
            "path": "/api/v1/reports/{case_id}",
            "description": "Generate an investigation report (json | html | text).",
        },
        {"method": "GET", "path": "/health", "description": "Service and provider health."},
        {
            "method": "GET",
            "path": "/api/v1/demo/cases",
            "description": "List the deterministic synthetic demo cases.",
        },
    ],
    "audit_fields": [
        "case_id",
        "analysis_id",
        "requested_at",
        "completed_at",
        "duration_ms",
        "provider.name",
        "provider.data_origin",
        "source_provenance[].retrieved_at",
    ],
    "error_codes": [
        "INVALID_WALLET",
        "UNSUPPORTED_CHAIN",
        "INVALID_REQUEST",
        "CASE_NOT_FOUND",
        "PROVIDER_NOT_CONFIGURED",
        "PROVIDER_UNAVAILABLE",
        "PROVIDER_TIMEOUT",
        "PROVIDER_RATE_LIMIT",
    ],
    "guarantees": [
        "Responses never assert wallet ownership or customer identity.",
        "Every result includes evidence and source provenance.",
        "Synthetic (demo) data is always labelled via provider.data_origin.",
        "Attribution and risk values are scores, not probabilities.",
    ],
}
