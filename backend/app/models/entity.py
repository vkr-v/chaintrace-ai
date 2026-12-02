"""Normalized entity model (labelled address)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from ..core.constants import ENTITY_UNKNOWN


@dataclass
class Entity:
    """A label attached to an address by a registry or intelligence provider.

    ``confidence`` is the *source* confidence (0-1) that the label is correct.
    It is NOT an attribution score.
    """

    address: str
    chain: str
    entity_type: str = ENTITY_UNKNOWN
    name: Optional[str] = None          # e.g. "Binance"
    vasp_id: Optional[str] = None       # link into the VASP registry
    category: Optional[str] = None      # exchange | mixer | sanctioned | ...
    source: str = "local_registry"
    confidence: float = 0.0
    tags: List[str] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)

    @property
    def is_labelled(self) -> bool:
        return self.entity_type != ENTITY_UNKNOWN

    def to_dict(self) -> Dict[str, Any]:
        return {
            "address": self.address,
            "chain": self.chain,
            "entity_type": self.entity_type,
            "name": self.name,
            "vasp_id": self.vasp_id,
            "category": self.category,
            "source": self.source,
            "confidence": round(self.confidence, 3),
            "tags": list(self.tags),
            "metadata": self.metadata,
        }
