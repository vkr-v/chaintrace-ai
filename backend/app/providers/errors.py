"""Provider error classification and retry policy (Phase 2).

Two different questions have to be answered about every provider failure:

    1. What kind of failure is this?   -> ``ErrorClass``
    2. Is retrying it worth doing?     -> ``ErrorClass.retryable``

Retrying a 401 is pointless and burns quota; retrying a 429 or a 503 is exactly
the right move. Classifying explicitly stops us from doing the wrong one, and
stops us from looping forever on a permanent error.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from ..core.constants import (
    STATE_ERROR,
    STATE_NOT_CONFIGURED,
    STATE_NO_DATA,
)


@dataclass(frozen=True)
class ErrorClass:
    """One classified failure mode."""

    code: str
    retryable: bool
    #: True when the caller should give up on this provider for this run
    #: (credentials or permissions are wrong; waiting will not help).
    permanent: bool
    state: str
    description: str

    def __str__(self) -> str:  # pragma: no cover - debugging aid
        return self.code


AUTH = ErrorClass(
    "AUTH", retryable=False, permanent=True, state=STATE_NOT_CONFIGURED,
    description="Rejected credentials or insufficient permissions (400/401/403).",
)
RATE_LIMIT = ErrorClass(
    "RATE_LIMIT", retryable=True, permanent=False, state=STATE_ERROR,
    description="Provider rate limit or quota exceeded (429).",
)
SERVER = ErrorClass(
    "SERVER", retryable=True, permanent=False, state=STATE_ERROR,
    description="Upstream server error (5xx).",
)
TIMEOUT = ErrorClass(
    "TIMEOUT", retryable=True, permanent=False, state=STATE_ERROR,
    description="Network timeout waiting for the provider.",
)
NETWORK = ErrorClass(
    "NETWORK", retryable=True, permanent=False, state=STATE_ERROR,
    description="Connection failure reaching the provider.",
)
MALFORMED = ErrorClass(
    "MALFORMED", retryable=False, permanent=False, state=STATE_ERROR,
    description="Response was not valid JSON or had an unexpected shape.",
)
EMPTY = ErrorClass(
    "EMPTY", retryable=False, permanent=False, state=STATE_NO_DATA,
    description="Provider responded successfully with no records.",
)
NOT_FOUND = ErrorClass(
    "NOT_FOUND", retryable=False, permanent=False, state=STATE_NO_DATA,
    description="Requested resource does not exist upstream (404).",
)
UNKNOWN = ErrorClass(
    "UNKNOWN", retryable=False, permanent=False, state=STATE_ERROR,
    description="Unclassified provider failure.",
)

ALL_CLASSES = (
    AUTH, RATE_LIMIT, SERVER, TIMEOUT, NETWORK, MALFORMED, EMPTY, NOT_FOUND, UNKNOWN,
)


def classify_status(status: int) -> ErrorClass:
    """Map an HTTP status code to an error class."""
    if status in (400, 401, 402, 403):
        return AUTH
    if status == 404:
        return NOT_FOUND
    if status == 429:
        return RATE_LIMIT
    if 500 <= status <= 599:
        return SERVER
    return UNKNOWN


def classify_exception(exc: BaseException) -> ErrorClass:
    """Map a Python exception to an error class (no HTTP status available)."""
    import json as _json
    import socket
    import urllib.error

    if isinstance(exc, urllib.error.HTTPError):
        return classify_status(int(getattr(exc, "code", 0) or 0))
    if isinstance(exc, socket.timeout) or isinstance(exc, TimeoutError):
        return TIMEOUT
    if isinstance(exc, urllib.error.URLError):
        reason = getattr(exc, "reason", None)
        if isinstance(reason, (socket.timeout, TimeoutError)):
            return TIMEOUT
        if "timed out" in str(reason).lower():
            return TIMEOUT
        return NETWORK
    if isinstance(exc, _json.JSONDecodeError):
        return MALFORMED
    if isinstance(exc, (ConnectionError, OSError)):
        return NETWORK
    return UNKNOWN


class ProviderRequestError(RuntimeError):
    """A classified provider failure.

    Carries the classification so adapters and the retry loop can make decisions
    without re-parsing error strings. The message never contains an API key.
    """

    def __init__(
        self,
        provider: str,
        error_class: ErrorClass,
        message: str,
        status: Optional[int] = None,
        attempts: int = 1,
    ) -> None:
        super().__init__(message)
        self.provider = provider
        self.error_class = error_class
        self.message = message
        self.status = status
        self.attempts = attempts

    @property
    def retryable(self) -> bool:
        return self.error_class.retryable

    @property
    def permanent(self) -> bool:
        return self.error_class.permanent

    def to_dict(self) -> dict:
        return {
            "provider": self.provider,
            "error_class": self.error_class.code,
            "retryable": self.error_class.retryable,
            "permanent": self.error_class.permanent,
            "status": self.status,
            "attempts": self.attempts,
            "message": self.message,
        }
