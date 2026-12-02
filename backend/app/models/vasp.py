"""VASP registry models."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List


@dataclass
class VaspAddress:
    """One known VASP-associated address."""

    address: str
    chain: str
    role: str = "hot_wallet"        # hot_wallet | deposit_address | treasury
    source: str = "local_registry"
    source_confidence: float = 0.5

    def to_dict(self) -> Dict[str, Any]:
        return {
            "address": self.address,
            "chain": self.chain,
            "role": self.role,
            "source": self.source,
            "source_confidence": round(self.source_confidence, 3),
        }


@dataclass
class Vasp:
    """A Virtual Asset Service Provider known to the prototype registry.

    The registry is intentionally small and is NOT comprehensive.
    """

    vasp_id: str
    name: str
    category: str = "centralized_exchange"
    jurisdiction: str = "UNKNOWN"
    source: str = "local_registry"
    source_confidence: float = 0.5
    addresses: List[VaspAddress] = field(default_factory=list)
    notes: str = ""

    def addresses_for_chain(self, chain: str) -> List[VaspAddress]:
        return [a for a in self.addresses if a.chain == chain]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "vasp_id": self.vasp_id,
            "name": self.name,
            "category": self.category,
            "jurisdiction": self.jurisdiction,
            "source": self.source,
            "source_confidence": round(self.source_confidence, 3),
            "addresses": [a.to_dict() for a in self.addresses],
            "notes": self.notes,
        }
