"""Bitquery adapter (GraphQL, Ethereum transfers).

Status: IMPLEMENTED BUT NOT VERIFIED against a live account. Bitquery's schema
(V1 vs Streaming/V2) and authentication (X-API-KEY vs OAuth Bearer token) differ
between accounts, so the exact query may need adjustment for your credentials.
No response is fabricated: if the query fails, the adapter returns an ERROR
state and the application falls back according to configuration.

Documentation: https://docs.bitquery.io/
"""

from __future__ import annotations

import asyncio
from typing import Any, Dict, List, Optional

from ..core.config import settings
from ..core.constants import DATA_LIVE
from ..core.logging_config import get_logger
from ..utils.formatting import safe_float
from .base import IntelligenceProvider, ProviderResult

log = get_logger("providers.bitquery")

ENDPOINT = "https://graphql.bitquery.io"

QUERY = """
query ($address: String!, $limit: Int!) {
  ethereum(network: ethereum) {
    transfers(
      any: [{sender: {is: $address}}, {receiver: {is: $address}}]
      options: {desc: "block.timestamp.time", limit: $limit}
    ) {
      transaction { hash }
      block { height timestamp { time(format: "%Y-%m-%dT%H:%M:%SZ") } }
      sender { address }
      receiver { address }
      currency { symbol }
      amount
      amount_usd: amount(in: USD)
    }
  }
}
"""


class BitqueryProvider(IntelligenceProvider):
    name = "bitquery"
    kind = "blockchain_data"
    data_origin = DATA_LIVE
    requires_api_key = True
    api_key_name = "BITQUERY_API_KEY"
    supported_chains = ("ethereum",)
    documentation = "https://docs.bitquery.io/"

    supports_pagination = True
    supports_token_transfers = True
    supports_native_transfers = True
    supports_usd_pricing = True          # amount(in: USD) - NOT verified live
    supports_block_timestamps = True
    supports_recursive_expansion = False
    rate_limit_note = "plan dependent; not verified"
    max_records_per_request = None

    def __init__(self, api_key: Optional[str] = None) -> None:
        super().__init__(api_key or settings.api_key("bitquery"))

    def _headers(self) -> Dict[str, str]:
        # Bitquery V1 accepts X-API-KEY; newer accounts use OAuth bearer tokens.
        # Both are sent so either credential type can work without code changes.
        return {
            "X-API-KEY": self.api_key,
            "Authorization": f"Bearer {self.api_key}",
        }

    def _fetch(self, wallet: str, limit: int) -> List[Dict[str, Any]]:
        payload = {"query": QUERY, "variables": {"address": wallet, "limit": limit}}
        response = self._http_post_json(ENDPOINT, payload, headers=self._headers())
        if response.get("errors"):
            first = response["errors"][0] if response["errors"] else {}
            raise RuntimeError(f"Bitquery GraphQL error: {first.get('message', 'unknown')}")
        data = ((response.get("data") or {}).get("ethereum") or {}).get("transfers")
        return data if isinstance(data, list) else []

    @staticmethod
    def _shape(transfer: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        sender = (transfer.get("sender") or {}).get("address")
        receiver = (transfer.get("receiver") or {}).get("address")
        if not sender or not receiver:
            return None
        block = transfer.get("block") or {}
        timestamp = ((block.get("timestamp") or {}) or {}).get("time")
        return {
            "tx_hash": (transfer.get("transaction") or {}).get("hash", ""),
            "from_address": sender,
            "to_address": receiver,
            "token": (transfer.get("currency") or {}).get("symbol") or "ETH",
            "amount": safe_float(transfer.get("amount")),
            "amount_usd": safe_float(
                transfer.get("amount_usd"), safe_float(transfer.get("amount"))
            ),
            "timestamp": timestamp,
            "block_number": int(safe_float(block.get("height"))),
        }

    async def get_transactions(self, wallet: str, chain: str) -> ProviderResult:
        if not self.is_configured():
            return ProviderResult.not_configured(self.name, "Set BITQUERY_API_KEY in .env.")
        if not self.supports_chain(chain):
            return ProviderResult.not_supported(self.name, f"chain:{chain}")
        limit = settings.MAX_TRANSACTIONS
        try:
            raw = await asyncio.to_thread(self._fetch, wallet, limit)
        except RuntimeError as exc:
            log.warning("Bitquery request failed: %s", exc)
            return ProviderResult.error(self.name, str(exc))

        shaped = [item for item in (self._shape(t) for t in raw) if item]
        if not shaped:
            return ProviderResult.no_data(
                self.name, "bitquery_graphql", "No transfers found for this address."
            )
        shaped.sort(key=lambda t: t.get("timestamp") or "")
        return ProviderResult.ok_result(
            data=shaped,
            provider=self.name,
            source="bitquery_graphql",
            data_origin=DATA_LIVE,
            record_count=len(shaped),
            verified="NOT_VERIFIED",
        )

    async def get_transfers(self, wallet: str, chain: str) -> ProviderResult:
        return await self.get_transactions(wallet, chain)
