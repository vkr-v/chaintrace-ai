"""Normalized transaction / transfer models.

Provider-specific JSON must never reach the engines; everything is converted
into these objects first (see app/utils/normalization.py).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Optional

from ..core.constants import DATA_SYNTHETIC, RETRIEVAL_PROVIDER


@dataclass
class Transaction:
    """A normalized value transfer between two addresses on one chain."""

    tx_hash: str
    chain: str
    from_address: str
    to_address: str
    token: str
    amount: float
    #: None means "no USD price was available" — never treat this as 0.0.
    amount_usd: Optional[float]
    timestamp: str                      # ISO-8601 UTC
    block_number: int = 0
    provider: str = "mock"
    data_origin: str = DATA_SYNTHETIC
    direction: Optional[str] = None     # in | out relative to the subject wallet
    metadata: Dict[str, Any] = field(default_factory=dict)

    # ----- retrieval provenance (Phase 1) -----
    #: How this copy of the record reached us: PROVIDER | CACHE | PUBLIC_REGISTRY.
    #: Distinct from ``data_origin``, which says whether the data is real.
    retrieval: str = RETRIEVAL_PROVIDER
    #: Which address's fetch produced this record (the expansion seed).
    fetched_for: Optional[str] = None
    #: BFS distance of ``fetched_for`` from the subject wallet (0 = subject).
    fetch_hop: int = 0
    #: Provider-side source identifier, e.g. "etherscan_v2".
    source: Optional[str] = None

    # ----- USD valuation provenance (Phase 3) -----
    #: AVAILABLE | UNAVAILABLE | PROXY_CURRENT
    valuation_status: str = "AVAILABLE"
    valuation_method: Optional[str] = None

    @property
    def usd_available(self) -> bool:
        return self.amount_usd is not None

    @property
    def usd_or_zero(self) -> float:
        """Numeric USD for aggregation, where an absent price contributes nothing.

        Use this ONLY for summing. Never use it to display or claim a value: a
        wallet with no priced transfers must not appear to have moved $0.
        """
        return float(self.amount_usd) if self.amount_usd is not None else 0.0

    @property
    def provenance(self) -> Dict[str, Any]:
        """Compact provenance record for evidence and reports."""
        return {
            "provider": self.provider,
            "source": self.source,
            "data_origin": self.data_origin,
            "retrieval": self.retrieval,
            "fetched_for": self.fetched_for,
            "fetch_hop": self.fetch_hop,
        }

    def to_dict(self) -> Dict[str, Any]:
        return {
            "tx_hash": self.tx_hash,
            "chain": self.chain,
            "from_address": self.from_address,
            "to_address": self.to_address,
            "token": self.token,
            "amount": self.amount,
            "amount_usd": (
                None if self.amount_usd is None else round(self.amount_usd, 2)
            ),
            "valuation_status": self.valuation_status,
            "valuation_method": self.valuation_method,
            "timestamp": self.timestamp,
            "block_number": self.block_number,
            "provider": self.provider,
            "data_origin": self.data_origin,
            "direction": self.direction,
            "metadata": self.metadata,
            "retrieval": self.retrieval,
            "fetched_for": self.fetched_for,
            "fetch_hop": self.fetch_hop,
            "source": self.source,
        }


# In this prototype a Transfer has the same normalized shape as a Transaction
# (token transfers and native transfers are unified). The alias keeps the
# vocabulary of the specification without duplicating logic.
Transfer = Transaction
