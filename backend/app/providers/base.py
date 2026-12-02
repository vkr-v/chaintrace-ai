"""Provider abstraction.

Every data source (mock, blockchain data provider, intelligence provider) is
implemented as an adapter behind ``IntelligenceProvider``. The ChainTrace engine
never sees provider-specific JSON: adapters return ``ProviderResult`` objects
whose ``data`` is already shaped for app/utils/normalization.py.

Unsupported or unconfigured capabilities return an explicit state instead of
fabricated data:
    OK | NO_DATA | NOT_SUPPORTED | NOT_CONFIGURED | ERROR
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from ..core.config import settings
from ..core.constants import (
    DATA_LIVE,
    DATA_SYNTHETIC,
    STATE_ERROR,
    STATE_NO_DATA,
    STATE_NOT_CONFIGURED,
    STATE_NOT_SUPPORTED,
    STATE_OK,
)
from ..core.logging_config import get_logger
from ..utils.formatting import utc_now_iso
from .errors import (
    EMPTY,
    MALFORMED,
    ProviderRequestError,
    classify_exception,
    classify_status,
)

log = get_logger("providers")


@dataclass
class ProviderResult:
    """Uniform provider response envelope."""

    state: str
    data: Any = None
    provider: str = "unknown"
    source: str = "unknown"
    data_origin: str = DATA_SYNTHETIC
    retrieved_at: str = field(default_factory=utc_now_iso)
    message: str = ""
    meta: Dict[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.state == STATE_OK

    @classmethod
    def ok_result(
        cls,
        data: Any,
        provider: str,
        source: str,
        data_origin: str,
        **meta: Any,
    ) -> "ProviderResult":
        return cls(
            state=STATE_OK,
            data=data,
            provider=provider,
            source=source,
            data_origin=data_origin,
            meta=meta,
        )

    @classmethod
    def no_data(cls, provider: str, source: str, message: str = "") -> "ProviderResult":
        return cls(
            state=STATE_NO_DATA,
            data=[],
            provider=provider,
            source=source,
            message=message or "Provider returned no data for this query.",
        )

    @classmethod
    def not_supported(cls, provider: str, capability: str) -> "ProviderResult":
        return cls(
            state=STATE_NOT_SUPPORTED,
            provider=provider,
            source=provider,
            message=f"'{capability}' is NOT SUPPORTED by provider '{provider}'.",
        )

    @classmethod
    def not_configured(cls, provider: str, hint: str = "") -> "ProviderResult":
        return cls(
            state=STATE_NOT_CONFIGURED,
            provider=provider,
            source=provider,
            message=(
                f"Provider '{provider}' is NOT CONFIGURED. "
                + (hint or "Set the corresponding API key in .env.")
            ),
        )

    @classmethod
    def error(
        cls,
        provider: str,
        message: str,
        error_class: str = "UNKNOWN",
        retryable: bool = False,
        permanent: bool = False,
        attempts: int = 1,
        status: Optional[int] = None,
    ) -> "ProviderResult":
        """Failure result carrying its classification (Phase 2).

        The classification lets callers decide whether a retry or a fallback is
        appropriate without parsing the message string.
        """
        return cls(
            state=STATE_ERROR,
            provider=provider,
            source=provider,
            message=message,
            meta={
                "error_class": error_class,
                "retryable": retryable,
                "permanent": permanent,
                "attempts": attempts,
                "http_status": status,
            },
        )

    @classmethod
    def from_request_error(cls, exc: ProviderRequestError) -> "ProviderResult":
        return cls(
            state=exc.error_class.state,
            provider=exc.provider,
            source=exc.provider,
            message=exc.message,
            meta=exc.to_dict(),
        )

    @property
    def error_class(self) -> str:
        return str(self.meta.get("error_class", "")) if self.meta else ""

    @property
    def retryable(self) -> bool:
        return bool(self.meta.get("retryable")) if self.meta else False

    @property
    def permanent(self) -> bool:
        return bool(self.meta.get("permanent")) if self.meta else False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "state": self.state,
            "provider": self.provider,
            "source": self.source,
            "data_origin": self.data_origin,
            "retrieved_at": self.retrieved_at,
            "message": self.message,
            "meta": self.meta,
        }


class IntelligenceProvider:
    """Common provider interface.

    Adapters override only what they genuinely support. Anything not overridden
    reports NOT_SUPPORTED, which keeps the engine honest about missing data.
    """

    name: str = "base"
    kind: str = "blockchain_data"          # blockchain_data | intelligence
    data_origin: str = DATA_LIVE
    requires_api_key: bool = True
    api_key_name: str = ""
    supported_chains: tuple = ("ethereum",)
    documentation: str = ""

    # ----- declared capabilities (Phase 2) -----
    # These are FACTS about each adapter, declared per subclass rather than
    # assumed. They stop the engine from expecting behaviour a provider does not
    # have, and they are surfaced verbatim at GET /api/v1/providers.
    supports_pagination: bool = False
    supports_token_transfers: bool = False
    supports_native_transfers: bool = False
    supports_usd_pricing: bool = False
    supports_block_timestamps: bool = False
    supports_recursive_expansion: bool = False   # provider-side tracing
    rate_limit_note: str = "unknown"
    max_records_per_request: Optional[int] = None

    def __init__(self, api_key: Optional[str] = None) -> None:
        self.api_key = (api_key or "").strip()

    # -------------------------------------------------------- declared caps --
    def declared_capabilities(self) -> Dict[str, Any]:
        """Honest, per-adapter capability declaration."""
        return {
            "pagination": self.supports_pagination,
            "token_transfers": self.supports_token_transfers,
            "native_transfers": self.supports_native_transfers,
            "usd_pricing": self.supports_usd_pricing,
            "block_timestamps": self.supports_block_timestamps,
            "recursive_expansion": self.supports_recursive_expansion,
            "rate_limit": self.rate_limit_note,
            "max_records_per_request": self.max_records_per_request,
            "timeout_seconds": settings.PROVIDER_TIMEOUT_SECONDS,
            "max_retries": settings.PROVIDER_MAX_RETRIES,
        }

    # ------------------------------------------------------------- status ----
    def is_configured(self) -> bool:
        return (not self.requires_api_key) or bool(self.api_key)

    def supports_chain(self, chain: str) -> bool:
        return chain in self.supported_chains

    def status(self) -> Dict[str, Any]:
        return {
            "provider": self.name,
            "kind": self.kind,
            "configured": self.is_configured(),
            "data_origin": self.data_origin,
            "supported_chains": list(self.supported_chains),
            "capabilities": self.capabilities(),
            "declared_capabilities": self.declared_capabilities(),
            "documentation": self.documentation,
        }

    def capabilities(self) -> Dict[str, bool]:
        cls = type(self)
        base = IntelligenceProvider
        return {
            "transactions": cls.get_transactions is not base.get_transactions,
            "transfers": cls.get_transfers is not base.get_transfers,
            "entity": cls.get_entity is not base.get_entity,
            "trace_flow": cls.trace_flow is not base.trace_flow,
            "risk": cls.get_risk is not base.get_risk,
        }

    # --------------------------------------------------------- capabilities --
    async def get_transactions(self, wallet: str, chain: str) -> ProviderResult:
        return ProviderResult.not_supported(self.name, "get_transactions")

    async def get_transfers(self, wallet: str, chain: str) -> ProviderResult:
        return ProviderResult.not_supported(self.name, "get_transfers")

    async def get_entity(self, address: str, chain: str) -> ProviderResult:
        return ProviderResult.not_supported(self.name, "get_entity")

    async def trace_flow(
        self, wallet: str, chain: str, max_hops: int = 3
    ) -> ProviderResult:
        """Provider-side fund-flow tracing.

        Most providers do not expose this; ChainTrace performs its own BFS
        tracing over normalized transactions instead.
        """
        return ProviderResult.not_supported(self.name, "trace_flow")

    async def get_risk(self, address: str, chain: str) -> ProviderResult:
        return ProviderResult.not_supported(self.name, "get_risk")

    # -------------------------------------------------------------- helpers --
    def _request_json(
        self,
        url: str,
        *,
        method: str = "GET",
        payload: Optional[Dict[str, Any]] = None,
        headers: Optional[Dict[str, str]] = None,
        timeout: Optional[float] = None,
        max_retries: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Blocking JSON request with classification and bounded retries.

        Call via ``asyncio.to_thread`` from an adapter.

        Retries apply ONLY to transient classes (429 / 5xx / timeout / network),
        with exponential backoff and a hard attempt ceiling. Permanent failures
        (401/403) raise on the first attempt: retrying them wastes quota and can
        trigger further rate limiting.

        Raises ``ProviderRequestError`` carrying the classification. The message
        never contains an API key.
        """
        import time as _time

        retries = (
            settings.PROVIDER_MAX_RETRIES if max_retries is None else max(0, int(max_retries))
        )
        timeout = timeout or settings.PROVIDER_TIMEOUT_SECONDS
        request_headers = {"Accept": "application/json",
                           "User-Agent": "ChainTraceAI/prototype"}
        if payload is not None:
            request_headers["Content-Type"] = "application/json"
        request_headers.update(headers or {})

        body = json.dumps(payload).encode("utf-8") if payload is not None else None
        last_error: Optional[ProviderRequestError] = None

        for attempt in range(1, retries + 2):
            request = urllib.request.Request(
                url, data=body, headers=request_headers, method=method
            )
            try:
                with urllib.request.urlopen(request, timeout=timeout) as response:
                    raw = response.read().decode("utf-8")
                    status = int(getattr(response, "status", 200) or 200)
            except Exception as exc:  # noqa: BLE001 - classified below
                error_class = classify_exception(exc)
                status = int(getattr(exc, "code", 0) or 0) or None
                last_error = ProviderRequestError(
                    provider=self.name,
                    error_class=error_class,
                    message=(
                        f"{error_class.code} from {self.name}"
                        + (f" (HTTP {status})" if status else "")
                        + f": {error_class.description}"
                    ),
                    status=status,
                    attempts=attempt,
                )
                if not error_class.retryable or attempt > retries:
                    raise last_error from exc
                delay = min(
                    settings.PROVIDER_RETRY_MAX_DELAY,
                    settings.PROVIDER_RETRY_BASE_DELAY * (2 ** (attempt - 1)),
                )
                log.info(
                    "Provider %s attempt %d/%d failed (%s); retrying in %.1fs",
                    self.name, attempt, retries + 1, error_class.code, delay,
                )
                _time.sleep(delay)
                continue

            if status >= 400:
                error_class = classify_status(status)
                last_error = ProviderRequestError(
                    provider=self.name,
                    error_class=error_class,
                    message=f"{error_class.code} from {self.name} (HTTP {status}).",
                    status=status,
                    attempts=attempt,
                )
                if not error_class.retryable or attempt > retries:
                    raise last_error
                _time.sleep(
                    min(
                        settings.PROVIDER_RETRY_MAX_DELAY,
                        settings.PROVIDER_RETRY_BASE_DELAY * (2 ** (attempt - 1)),
                    )
                )
                continue

            if not raw.strip():
                raise ProviderRequestError(
                    self.name, EMPTY, f"{self.name} returned an empty body.",
                    status=status, attempts=attempt,
                )
            try:
                parsed = json.loads(raw)
            except json.JSONDecodeError as exc:
                raise ProviderRequestError(
                    self.name, MALFORMED,
                    f"MALFORMED response from {self.name}: not valid JSON.",
                    status=status, attempts=attempt,
                ) from exc
            if not isinstance(parsed, dict):
                return {"result": parsed}
            return parsed

        # Unreachable: the loop either returns or raises.
        raise last_error or ProviderRequestError(
            self.name, MALFORMED, f"{self.name} request failed."
        )

    def _http_post_json(
        self,
        url: str,
        payload: Dict[str, Any],
        headers: Optional[Dict[str, str]] = None,
        timeout: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Blocking JSON POST. Call via asyncio.to_thread from adapters.

        Raises RuntimeError with a readable message on failure. API keys are
        never included in the raised message.
        """
        body = json.dumps(payload).encode("utf-8")
        request_headers = {"Content-Type": "application/json"}
        request_headers.update(headers or {})
        request = urllib.request.Request(
            url, data=body, headers=request_headers, method="POST"
        )
        timeout = timeout or settings.PROVIDER_TIMEOUT_SECONDS
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                raw = response.read().decode("utf-8")
        except urllib.error.HTTPError as exc:  # pragma: no cover - network path
            detail = ""
            try:
                detail = exc.read().decode("utf-8")[:400]
            except Exception:
                detail = ""
            raise RuntimeError(f"HTTP {exc.code} from {self.name}: {detail}") from exc
        except urllib.error.URLError as exc:  # pragma: no cover - network path
            raise RuntimeError(f"Network error contacting {self.name}: {exc.reason}") from exc
        except Exception as exc:  # pragma: no cover - network path
            raise RuntimeError(f"Unexpected error contacting {self.name}: {exc}") from exc
        try:
            return json.loads(raw)
        except json.JSONDecodeError as exc:
            raise RuntimeError(f"Invalid JSON from {self.name}.") from exc


class NotConfiguredProvider(IntelligenceProvider):
    """Placeholder used when a requested provider name is unknown."""

    name = "unavailable"

    def __init__(self, requested: str = "") -> None:
        super().__init__(None)
        self.requested = requested

    def is_configured(self) -> bool:
        return False


__all__ = [
    "IntelligenceProvider",
    "NotConfiguredProvider",
    "ProviderResult",
    "STATE_OK",
    "STATE_NO_DATA",
    "STATE_NOT_SUPPORTED",
    "STATE_NOT_CONFIGURED",
    "STATE_ERROR",
    "DATA_LIVE",
    "DATA_SYNTHETIC",
    "List",
]
