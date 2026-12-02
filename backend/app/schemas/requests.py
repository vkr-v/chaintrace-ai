"""Request parsing and validation (framework independent).

No pydantic dependency: the prototype runs on the Python standard library and
optionally under FastAPI. Validation lives in app/utils/validators.py so both
paths behave identically.
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from ..core.config import settings
from ..core.exceptions import InvalidRequestError
from ..utils.validators import (
    normalize_chain,
    validate_case_id,
    validate_max_hops,
    validate_wallet,
)


class AnalyzeRequest:
    """POST /api/v1/investigations/analyze"""

    def __init__(
        self,
        case_id: str,
        wallet: str,
        chain: str,
        max_hops: int,
        use_cache: bool = True,
        include_graph: bool = True,
        requested_by: Optional[str] = None,
    ) -> None:
        self.case_id = case_id
        self.wallet = wallet
        self.chain = chain
        self.max_hops = max_hops
        self.use_cache = use_cache
        self.include_graph = include_graph
        self.requested_by = requested_by

    @classmethod
    def parse(cls, payload: Optional[Dict[str, Any]]) -> "AnalyzeRequest":
        if not isinstance(payload, dict):
            raise InvalidRequestError("Request body must be a JSON object.")
        unknown = set(payload) - {
            "case_id",
            "wallet",
            "chain",
            "max_hops",
            "use_cache",
            "include_graph",
            "requested_by",
        }
        if unknown:
            raise InvalidRequestError(
                "Unknown field(s) in request body.", {"unknown_fields": sorted(unknown)}
            )
        chain = normalize_chain(payload.get("chain") or "ethereum")
        return cls(
            case_id=validate_case_id(payload.get("case_id")),
            wallet=validate_wallet(payload.get("wallet"), chain),
            chain=chain,
            max_hops=validate_max_hops(payload.get("max_hops"), settings.MAX_HOPS),
            use_cache=_as_bool(payload.get("use_cache"), True),
            include_graph=_as_bool(payload.get("include_graph"), True),
            requested_by=(str(payload["requested_by"])[:120] if payload.get("requested_by") else None),
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "case_id": self.case_id,
            "wallet": self.wallet,
            "chain": self.chain,
            "max_hops": self.max_hops,
            "use_cache": self.use_cache,
            "include_graph": self.include_graph,
            "requested_by": self.requested_by,
        }


class ReportRequest:
    """POST /api/v1/reports/{case_id}"""

    VALID_FORMATS = ("json", "html", "text", "pdf")

    def __init__(self, report_format: str, persist: bool, wallet: Optional[str], chain: str):
        self.format = report_format
        self.persist = persist
        self.wallet = wallet
        self.chain = chain

    @classmethod
    def parse(cls, payload: Optional[Dict[str, Any]]) -> "ReportRequest":
        payload = payload or {}
        if not isinstance(payload, dict):
            raise InvalidRequestError("Request body must be a JSON object.")
        report_format = str(payload.get("format", "json")).lower()
        if report_format not in cls.VALID_FORMATS:
            raise InvalidRequestError(
                f"Unsupported report format '{report_format}'.",
                {"supported_formats": list(cls.VALID_FORMATS)},
            )
        chain = normalize_chain(payload.get("chain") or "ethereum")
        wallet = payload.get("wallet")
        return cls(
            report_format=report_format,
            persist=_as_bool(payload.get("persist"), True),
            wallet=validate_wallet(wallet, chain) if wallet else None,
            chain=chain,
        )


def _as_bool(value: Any, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return bool(value)
