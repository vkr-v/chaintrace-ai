"""Evidence and provenance models."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class SourceProvenance:
    """Where a piece of evidence came from. Never fabricated."""

    provider: str
    source: str                       # local_registry | mock_dataset | alchemy | ...
    address: Optional[str] = None
    tx_hash: Optional[str] = None
    observed_at: Optional[str] = None       # timestamp of the blockchain event
    retrieved_at: Optional[str] = None      # when ChainTrace fetched it
    reason: str = ""
    data_origin: str = "DEMO_SYNTHETIC"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "provider": self.provider,
            "source": self.source,
            "address": self.address,
            "tx_hash": self.tx_hash,
            "observed_at": self.observed_at,
            "retrieved_at": self.retrieved_at,
            "reason": self.reason,
            "data_origin": self.data_origin,
        }


@dataclass
class Evidence:
    """A single explainable evidence item supporting a finding."""

    evidence_id: str
    kind: str                        # direct_deposit | path | volume | frequency | risk
    description: str
    strength: str = "MODERATE"       # STRONG | MODERATE | WEAK | INFORMATIONAL
    related_vasp: Optional[str] = None
    tx_hashes: List[str] = field(default_factory=list)
    addresses: List[str] = field(default_factory=list)
    values: Dict[str, Any] = field(default_factory=dict)
    provenance: List[SourceProvenance] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "evidence_id": self.evidence_id,
            "kind": self.kind,
            "description": self.description,
            "strength": self.strength,
            "related_vasp": self.related_vasp,
            "tx_hashes": self.tx_hashes[:10],
            "addresses": self.addresses,
            "values": self.values,
            "provenance": [p.to_dict() for p in self.provenance],
        }
