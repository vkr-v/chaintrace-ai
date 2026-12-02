"""Honest USD valuation (Phase 3).

The rule this module exists to enforce: **a token amount is not a USD value.**

Before this abstraction, adapters without a price feed set ``amount_usd`` equal
to the token quantity. That silently claimed 1000 SHIB was worth $1000, which
corrupts the volume feature in attribution scoring and any dollar figure in a
report.

Three explicit outcomes, never conflated:

    AVAILABLE     a price was applied; ``usd`` is a real number
    UNAVAILABLE   no price source for this token; ``usd`` is None
    PROXY_CURRENT a current spot price was used for a historical transfer,
                  only when explicitly enabled, and always labelled

``usd = None`` is deliberately not ``0.0``. Zero is a claim; None is an absence.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Optional

from ..core.config import settings
from ..utils.formatting import safe_float

# ---------------------------------------------------------------- statuses ---
VALUATION_AVAILABLE = "AVAILABLE"
VALUATION_UNAVAILABLE = "UNAVAILABLE"
VALUATION_PROXY_CURRENT = "PROXY_CURRENT"

VALUATION_STATUSES = (
    VALUATION_AVAILABLE,
    VALUATION_UNAVAILABLE,
    VALUATION_PROXY_CURRENT,
)

#: Fiat-pegged tokens can be valued 1:1 without a price feed. This is an
#: assumption about the peg, not a price lookup, so it is labelled as such.
STABLECOIN_PEGS: Dict[str, float] = {
    "USDT": 1.0,
    "USDC": 1.0,
    "DAI": 1.0,
    "BUSD": 1.0,
    "TUSD": 1.0,
    "USDP": 1.0,
    "PYUSD": 1.0,
    "FDUSD": 1.0,
    "GUSD": 1.0,
    "USDE": 1.0,
}

NATIVE_SYMBOLS = {"ETH", "WETH"}


@dataclass(frozen=True)
class TokenAmount:
    """A quantity of a token. Always preserved, price or no price."""

    amount: float
    symbol: str
    decimals: Optional[int] = None
    contract_address: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "amount": self.amount,
            "symbol": self.symbol,
            "decimals": self.decimals,
            "contract_address": self.contract_address,
        }


@dataclass(frozen=True)
class HistoricalPrice:
    """A price with its provenance. ``at`` is None for a current spot price."""

    symbol: str
    usd: float
    source: str
    at: Optional[str] = None
    is_current_spot: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "symbol": self.symbol,
            "usd": self.usd,
            "source": self.source,
            "at": self.at,
            "is_current_spot": self.is_current_spot,
        }


@dataclass
class USDValuation:
    """The result of trying to value a TokenAmount in USD."""

    token: TokenAmount
    usd: Optional[float]
    status: str
    method: str
    price: Optional[HistoricalPrice] = None
    note: str = ""
    metadata: Dict[str, Any] = field(default_factory=dict)

    @property
    def available(self) -> bool:
        return self.usd is not None

    @property
    def is_proxy(self) -> bool:
        return self.status == VALUATION_PROXY_CURRENT

    def to_dict(self) -> Dict[str, Any]:
        return {
            "token": self.token.to_dict(),
            "usd": None if self.usd is None else round(self.usd, 2),
            "status": self.status,
            "method": self.method,
            "price": self.price.to_dict() if self.price else None,
            "note": self.note,
            "metadata": self.metadata,
        }


class ValuationService:
    """Applies the valuation policy. Deterministic; never invents a price.

    ``native_price`` is the chain's native-asset USD price if the provider could
    supply one (e.g. Etherscan ``stats/ethprice``). It is a *current spot* price,
    so applying it to a historical transfer is a labelled approximation, gated by
    ``USE_CURRENT_PRICE_FOR_HISTORICAL``.
    """

    def __init__(
        self,
        native_price: Optional[float] = None,
        native_price_source: str = "unknown",
        allow_current_proxy: Optional[bool] = None,
    ) -> None:
        self.native_price = native_price if (native_price or 0) > 0 else None
        self.native_price_source = native_price_source
        self.allow_current_proxy = (
            settings.USE_CURRENT_PRICE_FOR_HISTORICAL
            if allow_current_proxy is None
            else allow_current_proxy
        )

    def value(
        self,
        token: TokenAmount,
        timestamp: Optional[str] = None,
        historical_price: Optional[HistoricalPrice] = None,
    ) -> USDValuation:
        symbol = (token.symbol or "").upper()
        amount = safe_float(token.amount)

        # 1. A genuine historical price is always preferred.
        if historical_price is not None and historical_price.usd > 0:
            return USDValuation(
                token=token,
                usd=amount * historical_price.usd,
                status=VALUATION_AVAILABLE,
                method="historical_price",
                price=historical_price,
            )

        # 2. Fiat-pegged tokens: 1:1 by peg, not by price lookup.
        if symbol in STABLECOIN_PEGS:
            peg = STABLECOIN_PEGS[symbol]
            return USDValuation(
                token=token,
                usd=amount * peg,
                status=VALUATION_AVAILABLE,
                method="stablecoin_peg",
                price=HistoricalPrice(symbol, peg, "assumed_fiat_peg", timestamp),
                note=f"{symbol} valued at its assumed 1:1 USD peg.",
            )

        # 3. Native asset with a current spot price: proxy, only if allowed.
        if symbol in NATIVE_SYMBOLS and self.native_price:
            if not self.allow_current_proxy:
                return USDValuation(
                    token=token,
                    usd=None,
                    status=VALUATION_UNAVAILABLE,
                    method="none",
                    note=(
                        "Only a current spot price is available and "
                        "USE_CURRENT_PRICE_FOR_HISTORICAL is disabled, so no USD "
                        "value is asserted for this historical transfer."
                    ),
                )
            price = HistoricalPrice(
                symbol=symbol,
                usd=self.native_price,
                source=self.native_price_source,
                at=None,
                is_current_spot=True,
            )
            return USDValuation(
                token=token,
                usd=amount * self.native_price,
                status=VALUATION_PROXY_CURRENT,
                method="current_spot_proxy",
                price=price,
                note=(
                    "Valued using the CURRENT spot price as a proxy for the "
                    "historical price. Treat the USD figure as approximate."
                ),
            )

        # 4. No price source. Keep the amount, assert no USD value.
        return USDValuation(
            token=token,
            usd=None,
            status=VALUATION_UNAVAILABLE,
            method="none",
            note=(
                f"No USD price source for {symbol or 'this token'}. The token "
                "amount is preserved; no USD value is asserted."
            ),
        )

    # -------------------------------------------------------------- summary ---
    @staticmethod
    def coverage(valuations) -> Dict[str, Any]:
        """Aggregate valuation coverage for reporting."""
        total = 0
        counts = {status: 0 for status in VALUATION_STATUSES}
        valued_usd = 0.0
        for valuation in valuations:
            total += 1
            counts[valuation.status] = counts.get(valuation.status, 0) + 1
            if valuation.usd is not None:
                valued_usd += valuation.usd
        priced = counts[VALUATION_AVAILABLE] + counts[VALUATION_PROXY_CURRENT]
        return {
            "records": total,
            "priced": priced,
            "unpriced": counts[VALUATION_UNAVAILABLE],
            "proxy_priced": counts[VALUATION_PROXY_CURRENT],
            "ratio": round(priced / total, 4) if total else 0.0,
            "total_usd": round(valued_usd, 2),
            "status": (
                VALUATION_UNAVAILABLE
                if priced == 0
                else ("PARTIAL" if counts[VALUATION_UNAVAILABLE] else VALUATION_AVAILABLE)
            ),
        }
