"""Normalized wallet model."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Optional


@dataclass
class Wallet:
    """A normalized blockchain address inside ChainTrace AI."""

    address: str
    chain: str
    first_seen: Optional[str] = None
    last_seen: Optional[str] = None
    tx_count: int = 0
    total_in_usd: float = 0.0
    total_out_usd: float = 0.0
    data_origin: str = "DEMO_SYNTHETIC"
    provider: str = "mock"
    labels: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "address": self.address,
            "chain": self.chain,
            "first_seen": self.first_seen,
            "last_seen": self.last_seen,
            "tx_count": self.tx_count,
            "total_in_usd": round(self.total_in_usd, 2),
            "total_out_usd": round(self.total_out_usd, 2),
            "data_origin": self.data_origin,
            "provider": self.provider,
            "labels": self.labels,
        }
