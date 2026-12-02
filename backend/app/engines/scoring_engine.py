"""Attribution Scoring Engine.

Deterministic, transparent, configurable. No machine learning, no LLM.

Features (each normalized to 0-100):
    directness       - is there a direct wallet -> VASP-address relationship?
    path_proximity   - how short is the shortest fund-flow path?
    entity_strength  - how reliable is the label on the destination address?
    frequency        - how many relevant interactions?
    volume           - how much relevant value moved?

Score = sum(weight_i * feature_i)  ->  0-100 attribution score.

The result is an attribution SCORE, not a probability, and never a claim of
ownership.
"""

from __future__ import annotations

from typing import Dict, List, Optional

from ..core.config import settings
from ..core.constants import ASSOCIATION_DIRECT, ASSOCIATION_INDIRECT
from ..core.logging_config import get_logger
from ..models.graph import FundFlowPath
from ..models.investigation import AttributionCandidate, AttributionResult
from ..utils.formatting import band, clamp

log = get_logger("engines.scoring")


class ScoringEngine:
    """Computes explainable attribution scores for VASP candidates."""

    def __init__(
        self,
        weights: Optional[Dict[str, float]] = None,
        frequency_cap: Optional[int] = None,
        volume_cap: Optional[float] = None,
    ) -> None:
        self.weights = dict(weights or settings.ATTRIBUTION_WEIGHTS)
        total = sum(self.weights.values())
        if total <= 0:
            raise ValueError("Attribution weights must sum to a positive value.")
        # Normalize so the score always lands on a 0-100 scale even if the
        # configured weights do not sum exactly to 1.0.
        self.weights = {k: v / total for k, v in self.weights.items()}
        self.frequency_cap = frequency_cap or settings.FREQUENCY_CAP_TX
        self.volume_cap = volume_cap or settings.VOLUME_CAP_USD

    # ------------------------------------------------------------- features --
    def feature_directness(self, best_path: FundFlowPath) -> float:
        """Direct deposit evidence. A direct relationship is the strongest signal."""
        if best_path.hops <= 1:
            return 100.0
        if best_path.hops == 2:
            return 45.0
        if best_path.hops == 3:
            return 20.0
        return 8.0

    def feature_path_proximity(self, hops: int, max_hops: int) -> float:
        """Shorter paths score higher (inverse-distance decay)."""
        if hops <= 0:
            return 100.0
        return clamp(100.0 / hops, 5.0, 100.0)

    @staticmethod
    def proximity_decay(hops: int) -> float:
        """Discount factor applied to label evidence as distance grows.

        A VASP label five hops away is weaker evidence about the subject wallet
        than the same label one hop away, even though the label itself is equally
        reliable. Factor: 1 / (1 + 0.5 * (hops - 1)).
        """
        if hops <= 1:
            return 1.0
        return 1.0 / (1.0 + 0.5 * (hops - 1))

    def feature_entity_strength(self, paths: List[FundFlowPath]) -> float:
        """Label reliability of the reached address, discounted by path distance."""
        scored: List[float] = []
        for path in paths:
            entity = path.destination_entity
            if entity is None:
                continue
            value = entity.confidence * 100.0
            # Deposit-address labels are the strongest possible evidence type.
            if "deposit_address" in (entity.tags or []):
                value = min(100.0, value + 10.0)
            scored.append(value * self.proximity_decay(path.hops))
        if not scored:
            return 0.0
        return clamp(max(scored))

    def feature_frequency(self, tx_count: int) -> float:
        if tx_count <= 0:
            return 0.0
        return clamp(100.0 * min(1.0, tx_count / max(self.frequency_cap, 1)))

    def feature_volume(self, volume_usd: float) -> float:
        if volume_usd <= 0:
            return 0.0
        return clamp(100.0 * min(1.0, volume_usd / max(self.volume_cap, 1.0)))

    # -------------------------------------------------------------- scoring --
    def score_candidate(
        self,
        vasp_id: str,
        vasp_name: str,
        category: str,
        paths: List[FundFlowPath],
        max_hops: int,
    ) -> AttributionCandidate:
        if not paths:
            raise ValueError("score_candidate requires at least one traced path.")

        best_path = min(paths, key=lambda p: (p.hops, -p.total_amount_usd))
        relevant_tx = sum(p.tx_count for p in paths)
        relevant_volume = sum(p.total_amount_usd for p in paths)

        # Activity reached through longer chains is weaker evidence about the
        # subject wallet, so frequency/volume are proximity-discounted.
        effective_tx = sum(p.tx_count * self.proximity_decay(p.hops) for p in paths)
        effective_volume = sum(
            p.total_amount_usd * self.proximity_decay(p.hops) for p in paths
        )

        features = {
            "directness": self.feature_directness(best_path),
            "path_proximity": self.feature_path_proximity(best_path.hops, max_hops),
            "entity_strength": self.feature_entity_strength(paths),
            "frequency": self.feature_frequency(int(round(effective_tx))),
            "volume": self.feature_volume(effective_volume),
        }
        contributions = {
            name: self.weights.get(name, 0.0) * value for name, value in features.items()
        }
        score = clamp(sum(contributions.values()))

        association = (
            ASSOCIATION_DIRECT if best_path.hops <= 1 else ASSOCIATION_INDIRECT
        )
        return AttributionCandidate(
            vasp_id=vasp_id,
            vasp_name=vasp_name,
            category=category,
            score=score,
            strength=self.strength_label(score),
            association=association,
            path_distance=best_path.hops,
            features=features,
            weighted_contributions=contributions,
            relevant_tx_count=relevant_tx,
            relevant_volume_usd=relevant_volume,
            best_path=best_path,
        )

    def rank(
        self,
        wallet: str,
        chain: str,
        candidates: List[AttributionCandidate],
    ) -> AttributionResult:
        ordered = sorted(candidates, key=lambda c: c.score, reverse=True)
        result = AttributionResult(
            wallet=wallet,
            chain=chain,
            candidates=ordered,
            weights_used={k: round(v, 4) for k, v in self.weights.items()},
        )
        if not ordered:
            result.attribution_found = False
            result.reason = (
                "NO_VASP_MATCH: no VASP-associated address was reached within the "
                "configured hop limit using the available data."
            )
            return result

        top = ordered[0]
        if top.score < settings.MIN_ATTRIBUTION_SCORE:
            result.attribution_found = False
            result.reason = (
                f"NO_STRONG_ASSOCIATION: highest candidate scored {top.score:.1f}/100, "
                f"below the configured minimum of {settings.MIN_ATTRIBUTION_SCORE:.0f}."
            )
            return result

        result.attribution_found = True
        result.nearest_vasp = top
        result.reason = (
            f"Strongest VASP association: {top.vasp_name} "
            f"({top.association}, path distance {top.path_distance})."
        )
        if len(ordered) > 1 and (top.score - ordered[1].score) < 8.0:
            result.reason += (
                " AMBIGUOUS: the top candidates are separated by less than 8 points; "
                "treat the ranking as inconclusive."
            )
        return result

    # --------------------------------------------------------------- labels --
    @staticmethod
    def strength_label(score: float) -> str:
        return band(score, settings.STRENGTH_BANDS, "INSUFFICIENT")

    def explain(self) -> Dict[str, object]:
        """Machine-readable description of the scoring model (for the UI/docs)."""
        return {
            "model": "deterministic_weighted_sum",
            "output": "attribution_score_0_100",
            "is_probability": False,
            "weights": {k: round(v, 4) for k, v in self.weights.items()},
            "feature_definitions": {
                "directness": "100 for a direct wallet->VASP-address relationship, decaying sharply with hops.",
                "path_proximity": "100/hops - inverse of the shortest fund-flow path length.",
                "entity_strength": "Label source confidence (deposit labels boosted), discounted by path distance.",
                "frequency": f"Proximity-discounted relevant interactions, normalized against a cap of {self.frequency_cap}.",
                "volume": f"Proximity-discounted relevant value, normalized against a cap of {self.volume_cap:,.0f} USD.",
            },
            "proximity_decay": "1 / (1 + 0.5 * (hops - 1)) applied to label, frequency and volume features",
            "strength_bands": [
                {"min_score": threshold, "label": label}
                for threshold, label in settings.STRENGTH_BANDS
            ],
            "minimum_attribution_score": settings.MIN_ATTRIBUTION_SCORE,
        }
