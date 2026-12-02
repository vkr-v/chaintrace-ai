"""Alchemy adapter - real Ethereum transfer history.

Uses the documented JSON-RPC method ``alchemy_getAssetTransfers`` on
https://eth-mainnet.g.alchemy.com/v2/<API_KEY>.

Only capabilities that Alchemy actually provides are implemented:
  * transactions / transfers  -> alchemy_getAssetTransfers
  * entity labels             -> NOT SUPPORTED (Alchemy is not an intelligence provider)
  * risk                      -> NOT SUPPORTED

USD pricing is NOT provided by this endpoint. Rather than fabricate prices, the
adapter values pegged stablecoins at 1:1 and reports every other token as
UNPRICED (``amount_usd = None``). It never equates a token quantity to a USD
value, so the volume feature simply has no input for unpriced transfers.
"""

from __future__ import annotations

import asyncio
from typing import Any, Dict, List, Optional

from ..core.config import settings
from ..core.constants import DATA_LIVE
from ..core.logging_config import get_logger
from ..utils.formatting import safe_float
from ..services.valuation import TokenAmount, ValuationService
from .base import IntelligenceProvider, ProviderResult

log = get_logger("providers.alchemy")

BASE_URL = "https://eth-mainnet.g.alchemy.com/v2/"
CATEGORIES = ["external", "erc20"]


def _hex_to_int(value: Any) -> int:
    try:
        if isinstance(value, str) and value.startswith("0x"):
            return int(value, 16)
        return int(value)
    except (TypeError, ValueError):
        return 0


class AlchemyProvider(IntelligenceProvider):
    name = "alchemy"
    kind = "blockchain_data"
    data_origin = DATA_LIVE
    requires_api_key = True
    api_key_name = "ALCHEMY_API_KEY"
    supported_chains = ("ethereum",)
    documentation = "https://docs.alchemy.com/reference/alchemy-getassettransfers"

    supports_pagination = True
    supports_token_transfers = True
    supports_native_transfers = True
    supports_usd_pricing = False         # endpoint returns no prices
    supports_block_timestamps = True
    supports_recursive_expansion = False
    rate_limit_note = "compute-unit based; see Alchemy plan limits"
    max_records_per_request = 1000

    def __init__(self, api_key: Optional[str] = None) -> None:
        super().__init__(api_key or settings.api_key("alchemy"))

    @property
    def endpoint(self) -> str:
        return f"{BASE_URL}{self.api_key}"

    # ------------------------------------------------------------- requests --
    def _fetch_transfers(self, wallet: str, direction: str, limit: int) -> List[Dict[str, Any]]:
        """direction: 'from' or 'to'."""
        params: Dict[str, Any] = {
            "fromBlock": "0x0",
            "toBlock": "latest",
            "category": CATEGORIES,
            "withMetadata": True,
            "excludeZeroValue": True,
            "maxCount": hex(min(1000, max(1, limit))),
            "order": "desc",
        }
        if direction == "from":
            params["fromAddress"] = wallet
        else:
            params["toAddress"] = wallet

        payload = {
            "id": 1,
            "jsonrpc": "2.0",
            "method": "alchemy_getAssetTransfers",
            "params": [params],
        }
        response = self._http_post_json(self.endpoint, payload)
        if "error" in response and response["error"]:
            message = str(response["error"].get("message", "unknown RPC error"))
            raise RuntimeError(f"Alchemy RPC error: {message}")
        result = response.get("result") or {}
        transfers = result.get("transfers") or []
        return transfers if isinstance(transfers, list) else []

    @staticmethod
    def _shape(transfer: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Map an Alchemy transfer into the shape normalization.py expects."""
        from_address = transfer.get("from")
        to_address = transfer.get("to")
        if not from_address or not to_address:
            return None
        metadata = transfer.get("metadata") or {}
        raw_contract = transfer.get("rawContract") or {}
        amount = safe_float(transfer.get("value"), 0.0)
        symbol = (transfer.get("asset") or "ETH").upper()
        # No native price feed is available here, so ETH resolves to UNAVAILABLE
        # while pegged stablecoins resolve to their 1:1 value.
        valuation = ValuationService(native_price=None).value(
            TokenAmount(
                amount=amount,
                symbol=symbol,
                contract_address=raw_contract.get("address"),
            ),
            timestamp=metadata.get("blockTimestamp"),
        )
        return {
            "tx_hash": transfer.get("hash", ""),
            "from_address": from_address,
            "to_address": to_address,
            "token": symbol,
            "amount": amount,
            # Phase 3: this endpoint returns no prices. Stablecoins can still be
            # valued at their peg; everything else is explicitly UNPRICED rather
            # than being silently equated to its token quantity.
            "amount_usd": valuation.usd,
            "valuation_status": valuation.status,
            "valuation_method": valuation.method,
            "timestamp": metadata.get("blockTimestamp"),
            "block_number": _hex_to_int(transfer.get("blockNum")),
            "category": transfer.get("category"),
            "contract_address": raw_contract.get("address"),
        }

    # ---------------------------------------------------------- capabilities -
    async def get_transactions(self, wallet: str, chain: str) -> ProviderResult:
        if not self.is_configured():
            return ProviderResult.not_configured(self.name, "Set ALCHEMY_API_KEY in .env.")
        if not self.supports_chain(chain):
            return ProviderResult.not_supported(self.name, f"chain:{chain}")

        limit = settings.MAX_TRANSACTIONS
        try:
            outgoing, incoming = await asyncio.gather(
                asyncio.to_thread(self._fetch_transfers, wallet, "from", limit),
                asyncio.to_thread(self._fetch_transfers, wallet, "to", limit),
            )
        except RuntimeError as exc:
            log.warning("Alchemy request failed: %s", exc)
            return ProviderResult.error(self.name, str(exc))

        shaped: List[Dict[str, Any]] = []
        seen = set()
        for transfer in list(outgoing) + list(incoming):
            item = self._shape(transfer)
            if item is None:
                continue
            key = (item["tx_hash"], item["from_address"], item["to_address"], item["amount"])
            if key in seen:
                continue
            seen.add(key)
            shaped.append(item)

        if not shaped:
            return ProviderResult.no_data(
                self.name, "alchemy_getAssetTransfers", "No transfers found for this address."
            )

        shaped.sort(key=lambda t: t.get("timestamp") or "")
        shaped = shaped[-limit:]
        return ProviderResult.ok_result(
            data=shaped,
            provider=self.name,
            source="alchemy_getAssetTransfers",
            data_origin=DATA_LIVE,
            record_count=len(shaped),
            usd_pricing=(
                "UNAVAILABLE"
                if all(item.get("amount_usd") is None for item in shaped)
                else "PARTIAL"
            ),
            unpriced_records=sum(1 for item in shaped if item.get("amount_usd") is None),
        )

    async def get_transfers(self, wallet: str, chain: str) -> ProviderResult:
        return await self.get_transactions(wallet, chain)
