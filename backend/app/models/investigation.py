"""Attribution, risk and investigation case models."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from .evidence import Evidence, SourceProvenance
from .graph import FundFlowPath


@dataclass
class AttributionCandidate:
    """One VASP candidate with an explainable, deterministic score."""

    vasp_id: str
    vasp_name: str
    category: str = "centralized_exchange"
    score: float = 0.0                      # 0-100 attribution score
    strength: str = "WEAK"
    association: str = "indirect"
    path_distance: Optional[int] = None
    features: Dict[str, float] = field(default_factory=dict)
    weighted_contributions: Dict[str, float] = field(default_factory=dict)
    relevant_tx_count: int = 0
    relevant_volume_usd: float = 0.0
    best_path: Optional[FundFlowPath] = None
    evidence: List[Evidence] = field(default_factory=list)
    provenance: List[SourceProvenance] = field(default_factory=list)

    def to_dict(self, include_details: bool = True) -> Dict[str, Any]:
        data: Dict[str, Any] = {
            "vasp_id": self.vasp_id,
            "vasp": self.vasp_name,
            "category": self.category,
            "score": round(self.score, 1),
            "strength": self.strength,
            "association": self.association,
            "path_distance": self.path_distance,
            "relevant_tx_count": self.relevant_tx_count,
            "relevant_volume_usd": round(self.relevant_volume_usd, 2),
        }
        if include_details:
            data.update(
                {
                    "features": {k: round(v, 1) for k, v in self.features.items()},
                    "weighted_contributions": {
                        k: round(v, 2) for k, v in self.weighted_contributions.items()
                    },
                    "best_path": self.best_path.to_dict() if self.best_path else None,
                    "evidence": [e.to_dict() for e in self.evidence],
                    "provenance": [p.to_dict() for p in self.provenance],
                }
            )
        return data


@dataclass
class AttributionResult:
    """Ranked VASP candidates plus the strongest association (if any)."""

    wallet: str
    chain: str
    candidates: List[AttributionCandidate] = field(default_factory=list)
    nearest_vasp: Optional[AttributionCandidate] = None
    attribution_found: bool = False
    reason: str = ""
    weights_used: Dict[str, float] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "wallet": self.wallet,
            "chain": self.chain,
            "attribution_found": self.attribution_found,
            "reason": self.reason,
            "weights_used": self.weights_used,
            "nearest_vasp": (
                self.nearest_vasp.to_dict() if self.nearest_vasp else None
            ),
            "candidates": [c.to_dict(include_details=False) for c in self.candidates],
        }


@dataclass
class RiskSignal:
    """A single risk indicator. Unavailable signals are explicitly marked."""

    name: str
    available: bool
    value: float = 0.0                 # normalized 0-100
    weight: float = 0.0
    description: str = ""
    evidence: List[Evidence] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "available": self.available,
            "value": round(self.value, 1) if self.available else None,
            "weight": round(self.weight, 3),
            "description": self.description,
            "status": "AVAILABLE" if self.available else "UNAVAILABLE",
        }


@dataclass
class RiskResult:
    """Prototype risk assessment - separate from VASP attribution."""

    wallet: str
    chain: str
    risk_score: float = 0.0
    risk_level: str = "MINIMAL"
    signals: List[RiskSignal] = field(default_factory=list)
    evidence: List[Evidence] = field(default_factory=list)
    coverage: float = 0.0              # share of weight that was measurable
    note: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "wallet": self.wallet,
            "chain": self.chain,
            "risk_score": round(self.risk_score, 1),
            "risk_level": self.risk_level,
            "signal_coverage": round(self.coverage, 2),
            "signals": [s.to_dict() for s in self.signals],
            "evidence": [e.to_dict() for e in self.evidence],
            "note": self.note,
        }


@dataclass
class InvestigationCase:
    """The complete ChainTrace AI analysis for one SAHYOG case."""

    case_id: str
    wallet: str
    chain: str
    requested_at: str
    completed_at: str
    provider: str
    data_origin: str
    analysis_id: str
    attribution: Optional[AttributionResult] = None
    risk: Optional[RiskResult] = None
    graph: Dict[str, Any] = field(default_factory=dict)
    timeline: List[Dict[str, Any]] = field(default_factory=list)
    evidence: List[Evidence] = field(default_factory=list)
    provenance: List[SourceProvenance] = field(default_factory=list)
    wallet_summary: Dict[str, Any] = field(default_factory=dict)
    warnings: List[str] = field(default_factory=list)
    narrative: str = ""
    duration_ms: int = 0
    #: Auditable record of the bounded recursive expansion (Phase 1).
    expansion: Dict[str, Any] = field(default_factory=dict)
    #: USD pricing coverage for the traced transaction set (Phase 3).
    valuation_coverage: Dict[str, Any] = field(default_factory=dict)
