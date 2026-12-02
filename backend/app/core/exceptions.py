"""ChainTrace AI exception hierarchy.

All exceptions carry an HTTP status code and a machine-readable code so that the
API layer can translate them into a stable error contract.
"""

from __future__ import annotations

from typing import Any, Dict, Optional


class ChainTraceError(Exception):
    """Base error for every ChainTrace AI failure."""

    status_code = 500
    code = "CHAINTRACE_ERROR"

    def __init__(self, message: str, details: Optional[Dict[str, Any]] = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details or {}

    def to_dict(self) -> Dict[str, Any]:
        return {
            "error": {
                "code": self.code,
                "message": self.message,
                "details": self.details,
            }
        }


class InvalidWalletError(ChainTraceError):
    status_code = 400
    code = "INVALID_WALLET"


class UnsupportedChainError(ChainTraceError):
    status_code = 400
    code = "UNSUPPORTED_CHAIN"


class InvalidRequestError(ChainTraceError):
    status_code = 400
    code = "INVALID_REQUEST"


class CaseNotFoundError(ChainTraceError):
    status_code = 404
    code = "CASE_NOT_FOUND"


class ProviderNotConfiguredError(ChainTraceError):
    status_code = 503
    code = "PROVIDER_NOT_CONFIGURED"


class ProviderUnavailableError(ChainTraceError):
    status_code = 502
    code = "PROVIDER_UNAVAILABLE"


class ProviderTimeoutError(ChainTraceError):
    status_code = 504
    code = "PROVIDER_TIMEOUT"


class ProviderRateLimitError(ChainTraceError):
    status_code = 429
    code = "PROVIDER_RATE_LIMIT"


class EmptyWalletHistoryError(ChainTraceError):
    status_code = 200  # handled as a valid "no data" analysis result
    code = "EMPTY_WALLET_HISTORY"
