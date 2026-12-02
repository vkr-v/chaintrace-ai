"""Wallet Service.

Lightweight wallet-level lookups (validation + activity summary) that do not
require a full attribution run.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from ..core.config import settings
from ..core.constants import ENTITY_UNKNOWN
from ..engines.graph_engine import GraphEngine
from ..engines.vasp_engine import VaspEngine
from ..utils.formatting import format_usd
from ..utils.validators import normalize_chain, validate_wallet
from .attribution_service import get_vasp_engine
from .transaction_service import TransactionService


class WalletService:
    def __init__(
        self,
        transaction_service: Optional[TransactionService] = None,
        vasp_engine: Optional[VaspEngine] = None,
    ) -> None:
        self.transactions = transaction_service or TransactionService()
        self.vasps = vasp_engine or get_vasp_engine()
        self.graphs = GraphEngine()

    async def summary(self, wallet: str, chain: str = "ethereum") -> Dict[str, Any]:
        chain = normalize_chain(chain)
        wallet = validate_wallet(wallet, chain)
        dataset = await self.transactions.fetch_wallet_dataset(wallet, chain)

        counterparties: Dict[str, Dict[str, Any]] = {}
        for tx in dataset.transactions:
            other = tx.to_address if tx.from_address == wallet else tx.from_address
            if other == wallet:
                continue
            record = counterparties.setdefault(
                other,
                {"address": other, "tx_count": 0, "volume_usd": 0.0, "label": None},
            )
            record["tx_count"] += 1
            record["volume_usd"] += tx.usd_or_zero

        for address, record in counterparties.items():
            entity = self.vasps.lookup(address, chain)
            if entity and entity.entity_type != ENTITY_UNKNOWN:
                record["label"] = entity.name
                record["entity_type"] = entity.entity_type
                record["vasp_id"] = entity.vasp_id

        top = sorted(
            counterparties.values(), key=lambda r: r["volume_usd"], reverse=True
        )[:15]
        for record in top:
            record["volume_usd"] = round(record["volume_usd"], 2)
            record["volume_display"] = format_usd(record["volume_usd"])

        tokens: Dict[str, float] = {}
        for tx in dataset.transactions:
            tokens[tx.token] = tokens.get(tx.token, 0.0) + tx.usd_or_zero

        return {
            "wallet": wallet,
            "chain": chain,
            "valid": True,
            "summary": dataset.summary.to_dict() if dataset.summary else {},
            "provider": {
                "name": dataset.provider,
                "source": dataset.source,
                "data_origin": dataset.data_origin,
                "state": dataset.provider_state,
                "cache_hit": dataset.cache_hit,
                "is_synthetic": dataset.data_origin != "LIVE_PROVIDER",
            },
            "transaction_count": len(dataset.transactions),
            "distinct_counterparties": len(counterparties),
            "top_counterparties": top,
            "tokens": [
                {"token": token, "volume_usd": round(volume, 2)}
                for token, volume in sorted(
                    tokens.items(), key=lambda kv: kv[1], reverse=True
                )
            ],
            "labelled_counterparties": [
                record for record in counterparties.values() if record.get("label")
            ][:15],
            "warnings": dataset.warnings,
            "disclaimer": settings.DISCLAIMER,
        }

    def validate(self, wallet: str, chain: str = "ethereum") -> Dict[str, Any]:
        chain = normalize_chain(chain)
        wallet = validate_wallet(wallet, chain)
        return {"wallet": wallet, "chain": chain, "valid": True}
