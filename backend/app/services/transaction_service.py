"""Provider-facing data service: fetch + normalize + cache.

This is the only place that talks to providers. It converts provider payloads
into normalized Transaction objects and caches results in SQLite to protect API
quota (logs CACHE HIT / CACHE MISS). API keys are never logged or cached.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from ..core.config import settings
from ..core.constants import (
    RETRIEVAL_CACHE,
    RETRIEVAL_PROVIDER,
    STATE_ERROR,
    STATE_NOT_CONFIGURED,
    STATE_NOT_SUPPORTED,
    STATE_NO_DATA,
)
from ..core.logging_config import get_logger
from ..db.repositories import CacheRepository
from ..models.transaction import Transaction
from ..models.wallet import Wallet
from ..providers.base import IntelligenceProvider, ProviderResult
from ..providers.registry import get_data_provider, get_provider
from ..utils.normalization import build_wallet_summary, normalize_transactions

log = get_logger("services.transaction")


@dataclass
class WalletDataset:
    """Normalized dataset for one wallet, plus honest provider metadata."""

    wallet: str
    chain: str
    transactions: List[Transaction] = field(default_factory=list)
    summary: Optional[Wallet] = None
    provider: str = "mock"
    source: str = "unknown"
    data_origin: str = "DEMO_SYNTHETIC"
    provider_state: str = "OK"
    provider_message: str = ""
    cache_hit: bool = False
    warnings: List[str] = field(default_factory=list)
    fell_back_to_mock: bool = False
    provider_meta: Dict[str, Any] = field(default_factory=dict)

    @property
    def is_empty(self) -> bool:
        return not self.transactions


class TransactionService:
    """Fetches and normalizes wallet activity from the active provider."""

    def __init__(
        self,
        provider: Optional[IntelligenceProvider] = None,
        cache: Optional[CacheRepository] = None,
    ) -> None:
        self.provider = provider or get_data_provider()
        self.cache = cache if cache is not None else CacheRepository()

    async def fetch_wallet_dataset(
        self, wallet: str, chain: str, use_cache: bool = True
    ) -> WalletDataset:
        wallet = wallet.lower()
        warnings: List[str] = []
        cache_key = self._cache_key(self.provider.name, chain, wallet, "transactions")

        cached: Optional[Dict[str, Any]] = None
        if use_cache and settings.CACHE_ENABLED:
            cached = self.cache.get(cache_key, settings.CACHE_TTL_SECONDS)

        if cached is not None:
            log.info("CACHE HIT  %s", cache_key)
            raw_records = cached.get("records", [])
            meta = cached.get("meta", {})
            provider_name = meta.get("provider", self.provider.name)
            source = meta.get("source", "cache")
            data_origin = meta.get("data_origin", self.provider.data_origin)
            transactions = normalize_transactions(
                raw_records,
                chain=chain,
                provider=provider_name,
                data_origin=data_origin,
                subject=wallet,
                limit=settings.MAX_TRANSACTIONS,
                retrieval=RETRIEVAL_CACHE,
                fetched_for=wallet,
                source=source,
            )
            return WalletDataset(
                wallet=wallet,
                chain=chain,
                transactions=transactions,
                summary=build_wallet_summary(
                    wallet, chain, transactions, provider_name, data_origin
                ),
                provider=provider_name,
                source=source,
                data_origin=data_origin,
                provider_state="OK",
                cache_hit=True,
                warnings=warnings,
                provider_meta=meta,
            )

        log.info("CACHE MISS %s", cache_key)
        provider = self.provider
        result = await self._safe_call(provider, wallet, chain)
        fell_back = False

        # 1. Cross-provider fallback: try other configured real providers before
        #    ever degrading to synthetic data. Real data from a second provider
        #    is strictly better than mock data.
        if not result.ok and provider.name != "mock":
            for name in self._fallback_chain(provider.name):
                candidate = get_provider(name)
                if not candidate.is_configured() or not candidate.supports_chain(chain):
                    continue
                warnings.append(
                    f"Provider '{provider.name}' returned {result.state}"
                    f"{self._classification(result)}. Trying fallback provider '{name}'."
                )
                log.warning(
                    "Provider '%s' unusable (%s); trying fallback '%s'.",
                    provider.name, result.state, name,
                )
                candidate_result = await self._safe_call(candidate, wallet, chain)
                if candidate_result.ok:
                    provider, result = candidate, candidate_result
                    break
                warnings.append(
                    f"Fallback provider '{name}' also returned {candidate_result.state}."
                )

        # 2. Last resort: MockProvider, only when explicitly permitted. Otherwise
        #    the failure is reported honestly rather than masked by synthetic data.
        if not result.ok and provider.name != "mock":
            if not settings.FALLBACK_TO_MOCK:
                warnings.append(
                    f"Provider '{provider.name}' failed{self._classification(result)} and "
                    "FALLBACK_TO_MOCK is disabled, so no synthetic substitute was used."
                )
            else:
                warnings.append(
                    f"Provider '{provider.name}' returned {result.state}: {result.message} "
                    "Falling back to MockProvider (SYNTHETIC data)."
                )
                log.warning(
                    "Provider '%s' unusable (%s). Falling back to mock.",
                    provider.name,
                    result.state,
                )
                provider = get_provider("mock")
                result = await self._safe_call(provider, wallet, chain)
                fell_back = True

        if not result.ok:
            # Even mock returned nothing -> genuinely empty history.
            return WalletDataset(
                wallet=wallet,
                chain=chain,
                transactions=[],
                summary=build_wallet_summary(
                    wallet, chain, [], provider.name, provider.data_origin
                ),
                provider=provider.name,
                source=result.source,
                data_origin=provider.data_origin,
                provider_state=result.state,
                provider_message=result.message,
                warnings=warnings,
                fell_back_to_mock=fell_back,
            )

        records = result.data if isinstance(result.data, list) else []
        transactions = normalize_transactions(
            records,
            chain=chain,
            provider=result.provider,
            data_origin=result.data_origin,
            subject=wallet,
            limit=settings.MAX_TRANSACTIONS,
            retrieval=RETRIEVAL_PROVIDER,
            fetched_for=wallet,
            source=result.source,
        )

        if settings.CACHE_ENABLED:
            self.cache.set(
                self._cache_key(provider.name, chain, wallet, "transactions"),
                {
                    "records": records,
                    "meta": {
                        "provider": result.provider,
                        "source": result.source,
                        "data_origin": result.data_origin,
                        **result.meta,
                    },
                },
            )

        unpriced = sum(1 for t in transactions if not t.usd_available)
        if transactions and unpriced == len(transactions):
            warnings.append(
                "USD pricing is UNAVAILABLE for every transfer from this provider. "
                "Token amounts are preserved, but no USD value is asserted and the "
                "volume feature is unavailable."
            )
        elif unpriced:
            warnings.append(
                f"USD pricing is PARTIAL: {unpriced} of {len(transactions)} transfers "
                "have no price source. Their token amounts are preserved and they "
                "contribute no USD value."
            )
        if any(t.valuation_status == "PROXY_CURRENT" for t in transactions):
            warnings.append(
                "Some transfers were valued using the CURRENT spot price as a proxy "
                "for the historical price; treat those USD figures as approximate."
            )
        if result.meta.get("verified") == "NOT_VERIFIED":
            warnings.append(
                f"Provider '{result.provider}' integration is NOT VERIFIED against a live account."
            )

        return WalletDataset(
            wallet=wallet,
            chain=chain,
            transactions=transactions,
            summary=build_wallet_summary(
                wallet, chain, transactions, result.provider, result.data_origin
            ),
            provider=result.provider,
            source=result.source,
            data_origin=result.data_origin,
            provider_state=result.state,
            provider_message=result.message,
            warnings=warnings,
            fell_back_to_mock=fell_back,
            provider_meta=result.meta,
        )

    # ------------------------------------------------------------- internals -
    @staticmethod
    async def _safe_call(
        provider: IntelligenceProvider, wallet: str, chain: str
    ) -> ProviderResult:
        """Call the provider without ever letting an exception escape."""
        try:
            result = await provider.get_transactions(wallet, chain)
        except Exception as exc:  # pragma: no cover - defensive
            log.exception("Provider '%s' raised: %s", provider.name, exc)
            return ProviderResult.error(provider.name, f"Unhandled provider error: {exc}")
        if result.state in (
            STATE_NOT_SUPPORTED,
            STATE_NOT_CONFIGURED,
            STATE_ERROR,
            STATE_NO_DATA,
        ):
            log.info("Provider '%s' state=%s", provider.name, result.state)
        return result

    @staticmethod
    def _fallback_chain(primary: str) -> List[str]:
        """Provider names to try when ``primary`` fails, from PROVIDER_FALLBACK_CHAIN."""
        raw = (settings.PROVIDER_FALLBACK_CHAIN or "").strip()
        if not raw:
            return []
        names = [n.strip().lower() for n in raw.split(",") if n.strip()]
        return [n for n in names if n not in (primary.lower(), "mock")]

    @staticmethod
    def _classification(result: ProviderResult) -> str:
        """Readable classification suffix, e.g. " (RATE_LIMIT, retryable)"."""
        if not result.error_class:
            return ""
        flags = []
        if result.retryable:
            flags.append("retryable")
        if result.permanent:
            flags.append("permanent")
        suffix = f", {', '.join(flags)}" if flags else ""
        return f" ({result.error_class}{suffix})"

    @staticmethod
    def _cache_key(provider: str, chain: str, wallet: str, query_type: str) -> str:
        return f"{provider}:{chain}:{wallet.lower()}:{query_type}"

    def provider_status(self) -> Dict[str, Any]:
        return self.provider.status()

    @staticmethod
    def serialize_transactions(transactions: List[Transaction]) -> str:
        return json.dumps([t.to_dict() for t in transactions])
