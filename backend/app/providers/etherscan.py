"""Etherscan adapter - real Ethereum data on the FREE API tier.

Why this adapter exists: it is the only genuinely free source that gives us both
halves of what ChainTrace needs on one key —

  * real transaction history   -> account/txlist  + account/tokentx
  * real USD pricing for ETH   -> stats/ethprice

Free tier (verified from the official docs, 2026-06):
  3 calls/second, up to 100,000 calls/day, no credit card.
  Get a key at https://etherscan.io/myapikey

Endpoints used (Etherscan API v2, single multichain base URL):
  GET https://api.etherscan.io/v2/api?chainid=1&module=account&action=txlist
  GET https://api.etherscan.io/v2/api?chainid=1&module=account&action=tokentx
  GET https://api.etherscan.io/v2/api?chainid=1&module=stats&action=ethprice

Deliberately NOT used: module=nametag (getaddresstag). That endpoint returns
exchange labels, but it is a PRO endpoint restricted to the Pro Plus tier, so we
do not pretend to have it. Entity labels come from our own registry instead,
which `scripts/build_registry.py` builds from free public sources.

Pricing honesty:
  ETH / WETH        -> priced with the live ETH/USD rate from stats/ethprice
  known stablecoins -> priced 1:1 (USDT, USDC, DAI, BUSD, TUSD, USDP, FDUSD)
  anything else     -> token amount is kept, amount_usd is 0, and the response
                       carries a warning. We never invent a price.
"""

from __future__ import annotations

import asyncio
import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

from ..core.config import settings
from ..core.constants import DATA_LIVE
from ..core.logging_config import get_logger
from ..utils.formatting import safe_float, safe_int
from .base import IntelligenceProvider, ProviderResult
from .errors import ProviderRequestError
from ..services.valuation import TokenAmount, ValuationService

log = get_logger("providers.etherscan")

BASE_URL = "https://api.etherscan.io/v2/api"
CHAIN_IDS = {"ethereum": "1"}

#: Tokens we can price honestly without an external price feed.
STABLECOINS = {
    "USDT": 1.0,
    "USDC": 1.0,
    "DAI": 1.0,
    "BUSD": 1.0,
    "TUSD": 1.0,
    "USDP": 1.0,
    "FDUSD": 1.0,
    "PYUSD": 1.0,
}
ETH_SYMBOLS = {"ETH", "WETH"}

WEI = 10 ** 18


class EtherscanProvider(IntelligenceProvider):
    name = "etherscan"
    kind = "blockchain_data"
    data_origin = DATA_LIVE
    requires_api_key = True
    api_key_name = "ETHERSCAN_API_KEY"
    supported_chains = ("ethereum",)
    documentation = "https://docs.etherscan.io/ (free tier: 3 calls/s, 100k/day)"

    # Declared capabilities (verified against the official docs).
    supports_pagination = True
    supports_token_transfers = True
    supports_native_transfers = True
    supports_usd_pricing = True          # ETH via stats/ethprice + stablecoin pegs
    supports_block_timestamps = True
    supports_recursive_expansion = False  # ChainTrace does its own BFS
    rate_limit_note = "free tier: 3 calls/second, 100,000 calls/day"
    max_records_per_request = 10_000

    def __init__(self, api_key: Optional[str] = None) -> None:
        super().__init__(api_key or settings.api_key("etherscan"))
        self._eth_price: Optional[float] = None

    # ------------------------------------------------------------ transport --
    def _get(self, params: Dict[str, str]) -> Dict[str, Any]:
        """Blocking GET returning parsed JSON. Never leaks the API key."""
        query = dict(params)
        query["apikey"] = self.api_key
        url = f"{BASE_URL}?{urllib.parse.urlencode(query)}"
        # Shared helper: classifies failures and retries only transient ones.
        return self._request_json(url, method="GET")

    @staticmethod
    def _records(payload: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], str]:
        """Extract the result list, distinguishing 'no records' from an error.

        Etherscan returns status='0' both for genuine errors and for a valid
        query with zero results, so the message must be inspected.
        """
        status = str(payload.get("status", ""))
        message = str(payload.get("message", ""))
        result = payload.get("result")
        if status == "1" and isinstance(result, list):
            return result, ""
        if "no transactions found" in str(result).lower() or "No records found" in message:
            return [], ""
        if "no transactions found" in message.lower():
            return [], ""
        detail = result if isinstance(result, str) else message
        return [], str(detail or "unknown Etherscan error")

    # ------------------------------------------------------------- fetchers --
    def _fetch_eth_price(self) -> Optional[float]:
        try:
            payload = self._get({"chainid": "1", "module": "stats", "action": "ethprice"})
        except (ProviderRequestError, RuntimeError) as exc:
            # Pricing is optional: without it we report UNAVAILABLE rather than
            # failing the whole fetch or inventing a price.
            log.warning("Could not fetch ETH price: %s", exc)
            return None
        result = payload.get("result")
        if isinstance(result, dict):
            price = safe_float(result.get("ethusd"), 0.0)
            if price > 0:
                return price
        return None

    def _fetch_native(self, wallet: str, chain_id: str, limit: int) -> List[Dict[str, Any]]:
        payload = self._get({
            "chainid": chain_id,
            "module": "account",
            "action": "txlist",
            "address": wallet,
            "startblock": "0",
            "endblock": "99999999",
            "page": "1",
            "offset": str(min(10_000, max(1, limit))),
            "sort": "desc",
        })
        records, error = self._records(payload)
        if error:
            raise RuntimeError(f"txlist: {error}")
        return records

    def _fetch_tokens(self, wallet: str, chain_id: str, limit: int) -> List[Dict[str, Any]]:
        payload = self._get({
            "chainid": chain_id,
            "module": "account",
            "action": "tokentx",
            "address": wallet,
            "startblock": "0",
            "endblock": "99999999",
            "page": "1",
            "offset": str(min(10_000, max(1, limit))),
            "sort": "desc",
        })
        records, error = self._records(payload)
        if error:
            raise RuntimeError(f"tokentx: {error}")
        return records

    # -------------------------------------------------------------- shaping --
    def _shape_native(self, tx: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Native ETH transfer -> normalization-ready dict."""
        to_address = tx.get("to")
        from_address = tx.get("from")
        if not to_address or not from_address:
            return None                      # contract creation: no counterparty
        if str(tx.get("isError", "0")) == "1":
            return None                      # failed transaction moved no value
        amount = safe_float(tx.get("value"), 0.0) / WEI
        if amount <= 0:
            return None                      # contract call with no value transfer
        valuation = self._value(amount, "ETH", self._iso(tx.get("timeStamp")))
        return {
            "tx_hash": tx.get("hash", ""),
            "from_address": from_address,
            "to_address": to_address,
            "token": "ETH",
            "amount": amount,
            # None (not 0.0) when no price could be applied: absence, not zero.
            "amount_usd": valuation.usd,
            "valuation_status": valuation.status,
            "valuation_method": valuation.method,
            "timestamp": self._iso(tx.get("timeStamp")),
            "block_number": safe_int(tx.get("blockNumber")),
            "category": "native",
            "priced": valuation.available,
        }

    def _shape_token(self, tx: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """ERC-20 transfer -> normalization-ready dict."""
        to_address = tx.get("to")
        from_address = tx.get("from")
        if not to_address or not from_address:
            return None
        decimals = safe_int(tx.get("tokenDecimal"), 18)
        if decimals < 0 or decimals > 36:
            decimals = 18
        amount = safe_float(tx.get("value"), 0.0) / (10 ** decimals)
        if amount <= 0:
            return None
        symbol = (tx.get("tokenSymbol") or "TOKEN").upper()

        valuation = self._value(
            amount, symbol, self._iso(tx.get("timeStamp")),
            contract_address=tx.get("contractAddress"), decimals=decimals,
        )
        return {
            "tx_hash": tx.get("hash", ""),
            "from_address": from_address,
            "to_address": to_address,
            "token": symbol,
            "amount": amount,
            # None (not 0.0) when unpriced: 1000 SHIB is not $1000.
            "amount_usd": valuation.usd,
            "valuation_status": valuation.status,
            "valuation_method": valuation.method,
            "timestamp": self._iso(tx.get("timeStamp")),
            "block_number": safe_int(tx.get("blockNumber")),
            "category": "erc20",
            "contract_address": tx.get("contractAddress"),
            "token_name": tx.get("tokenName"),
            "priced": valuation.available,
        }

    def _value(
        self,
        amount: float,
        symbol: str,
        timestamp: Optional[str],
        contract_address: Optional[str] = None,
        decimals: Optional[int] = None,
    ):
        """Apply the honest valuation policy to one transfer."""
        service = ValuationService(
            native_price=self._eth_price,
            native_price_source="etherscan_stats_ethprice",
        )
        return service.value(
            TokenAmount(
                amount=amount,
                symbol=symbol,
                decimals=decimals,
                contract_address=contract_address,
            ),
            timestamp=timestamp,
        )

    @staticmethod
    def _iso(unix_seconds: Any) -> Optional[str]:
        seconds = safe_int(unix_seconds, 0)
        if seconds <= 0:
            return None
        from datetime import datetime, timezone

        return (
            datetime.fromtimestamp(seconds, tz=timezone.utc)
            .replace(microsecond=0)
            .isoformat()
            .replace("+00:00", "Z")
        )

    # ---------------------------------------------------------- capabilities -
    async def get_transactions(self, wallet: str, chain: str) -> ProviderResult:
        if not self.is_configured():
            return ProviderResult.not_configured(
                self.name,
                "Get a free key at https://etherscan.io/myapikey and set "
                "ETHERSCAN_API_KEY in .env.",
            )
        chain_id = CHAIN_IDS.get(chain)
        if chain_id is None:
            return ProviderResult.not_supported(self.name, f"chain:{chain}")

        limit = settings.MAX_TRANSACTIONS

        # Price first so both shapers can use it. A pricing failure is not fatal.
        if self._eth_price is None:
            self._eth_price = await asyncio.to_thread(self._fetch_eth_price)

        # The free tier allows 3 calls/second; two sequential calls stay well
        # inside that without needing a rate limiter.
        native: List[Dict[str, Any]] = []
        tokens: List[Dict[str, Any]] = []
        errors: List[str] = []
        failures: List[ProviderRequestError] = []

        for label, fetch in (("txlist", self._fetch_native), ("tokentx", self._fetch_tokens)):
            try:
                records = await asyncio.to_thread(fetch, wallet, chain_id, limit)
            except ProviderRequestError as exc:
                failures.append(exc)
                errors.append(f"{label}: {exc.message}")
            except RuntimeError as exc:
                errors.append(f"{label}: {exc}")
            else:
                if label == "txlist":
                    native = records
                else:
                    tokens = records

        # Both streams failed: surface the classification so the caller can
        # decide between retry, cross-provider fallback, or giving up.
        if errors and not native and not tokens:
            message = "; ".join(errors)
            log.warning("Etherscan request failed: %s", message)
            if failures:
                worst = next((f for f in failures if f.permanent), failures[0])
                return ProviderResult.error(
                    self.name,
                    message,
                    error_class=worst.error_class.code,
                    retryable=worst.retryable,
                    permanent=worst.permanent,
                    attempts=worst.attempts,
                    status=worst.status,
                )
            return ProviderResult.error(self.name, message)

        shaped: List[Dict[str, Any]] = []
        for record in native:
            item = self._shape_native(record)
            if item:
                shaped.append(item)
        for record in tokens:
            item = self._shape_token(record)
            if item:
                shaped.append(item)

        if not shaped:
            return ProviderResult.no_data(
                self.name,
                "etherscan_v2",
                "No value-bearing transfers found for this address on Ethereum mainnet.",
            )

        # Keep the most recent `limit` records after merging both streams.
        shaped.sort(key=lambda t: t.get("timestamp") or "")
        shaped = shaped[-limit:]

        unpriced = sum(1 for t in shaped if not t.get("priced"))
        meta: Dict[str, Any] = {
            "record_count": len(shaped),
            "native_count": len(native),
            "token_count": len(tokens),
            "eth_usd_price": self._eth_price,
            "unpriced_records": unpriced,
            "tier": "free",
        }
        if self._eth_price is None:
            meta["usd_pricing"] = "UNAVAILABLE"
        elif unpriced:
            meta["usd_pricing"] = "PARTIAL"
        else:
            meta["usd_pricing"] = "AVAILABLE"
        if errors:
            meta["partial_errors"] = errors

        return ProviderResult.ok_result(
            data=shaped,
            provider=self.name,
            source="etherscan_v2",
            data_origin=DATA_LIVE,
            **meta,
        )

    async def get_transfers(self, wallet: str, chain: str) -> ProviderResult:
        return await self.get_transactions(wallet, chain)
