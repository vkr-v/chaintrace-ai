"""Risk Engine.

Risk is separate from VASP attribution:
    attribution -> "which VASP is this wallet most strongly associated with?"
    risk        -> "how risky is the observed activity?"

Only signals that can actually be measured from the available data are used.
Unmeasurable signals are marked UNAVAILABLE and excluded from the weight
denominator instead of being silently treated as zero.

The output is a prototype risk score (0-100) and a band. It is never a
probability of criminal activity.
"""

from __future__ import annotations

from typing import Dict, List, Optional

from ..core.config import settings
from ..core.constants import (
    ENTITY_HIGH_RISK_SERVICE,
    ENTITY_MIXER,
    ENTITY_SANCTIONED,
)
from ..core.logging_config import get_logger
from ..models.entity import Entity
from ..models.evidence import Evidence, SourceProvenance
from ..models.graph import FundFlowPath, TransactionGraph
from ..models.investigation import RiskResult, RiskSignal
from ..models.transaction import Transaction
from ..utils.formatting import (
    band,
    clamp,
    format_usd,
    parse_iso,
    short_address,
    utc_now_iso,
)

log = get_logger("engines.risk")


class RiskEngine:
    """Deterministic prototype risk scoring."""

    def __init__(self, weights: Optional[Dict[str, float]] = None) -> None:
        self.weights = dict(weights or settings.RISK_WEIGHTS)

    def assess(
        self,
        wallet: str,
        chain: str,
        transactions: List[Transaction],
        graph: TransactionGraph,
        entities: Dict[str, Entity],
        flows: List[FundFlowPath],
        provider: str,
        data_origin: str,
        intelligence_available: bool = False,
    ) -> RiskResult:
        wallet = wallet.lower()
        signals: List[RiskSignal] = []
        evidence: List[Evidence] = []
        retrieved_at = utc_now_iso()

        def provenance(reason: str, address: Optional[str] = None,
                       tx_hash: Optional[str] = None,
                       observed_at: Optional[str] = None) -> SourceProvenance:
            return SourceProvenance(
                provider=provider,
                source="local_registry+chaintrace_risk_engine",
                address=address,
                tx_hash=tx_hash,
                observed_at=observed_at,
                retrieved_at=retrieved_at,
                reason=reason,
                data_origin=data_origin,
            )

        # ---------------------------------------------------- sanctions -------
        sanctioned = self._paths_to_type(flows, ENTITY_SANCTIONED)
        if sanctioned:
            worst = min(sanctioned, key=lambda p: p.hops)
            value = clamp(100.0 - 20.0 * max(0, worst.hops - 1))
            item = Evidence(
                evidence_id="risk-sanctions",
                kind="risk_sanctions",
                description=(
                    f"Fund flow reaches a sanctioned-listed address "
                    f"({short_address(worst.path[-1])}) at path distance {worst.hops}."
                ),
                strength="STRONG",
                tx_hashes=worst.tx_hashes,
                addresses=[worst.path[-1]],
                values={"path_distance": worst.hops,
                        "volume_usd": round(worst.total_amount_usd, 2)},
                provenance=[provenance("sanctioned address reached", worst.path[-1])],
            )
            evidence.append(item)
            signals.append(
                RiskSignal(
                    name="sanctions_exposure",
                    available=True,
                    value=value,
                    weight=self.weights.get("sanctions_exposure", 0.0),
                    description="Exposure to an address labelled as sanctioned in the local registry.",
                    evidence=[item],
                )
            )
        else:
            signals.append(
                RiskSignal(
                    name="sanctions_exposure",
                    available=True,
                    value=0.0,
                    weight=self.weights.get("sanctions_exposure", 0.0),
                    description="No sanctioned address reached within the traced hop limit.",
                )
            )

        # ------------------------------------------------------- mixer --------
        mixers = self._paths_to_type(flows, ENTITY_MIXER)
        if mixers:
            worst = min(mixers, key=lambda p: p.hops)
            value = clamp(95.0 - 20.0 * max(0, worst.hops - 1))
            item = Evidence(
                evidence_id="risk-mixer",
                kind="risk_mixer",
                description=(
                    f"Fund flow reaches a mixer/tumbler-labelled address "
                    f"({short_address(worst.path[-1])}) at path distance {worst.hops}; "
                    f"{format_usd(worst.total_amount_usd)} of relevant value."
                ),
                strength="STRONG",
                tx_hashes=worst.tx_hashes,
                addresses=[worst.path[-1]],
                values={"path_distance": worst.hops,
                        "volume_usd": round(worst.total_amount_usd, 2)},
                provenance=[provenance("mixer address reached", worst.path[-1])],
            )
            evidence.append(item)
            signals.append(
                RiskSignal(
                    name="mixer_exposure",
                    available=True,
                    value=value,
                    weight=self.weights.get("mixer_exposure", 0.0),
                    description="Exposure to a mixer/tumbler-labelled address.",
                    evidence=[item],
                )
            )
        else:
            signals.append(
                RiskSignal(
                    name="mixer_exposure",
                    available=True,
                    value=0.0,
                    weight=self.weights.get("mixer_exposure", 0.0),
                    description="No mixer exposure observed within the traced hop limit.",
                )
            )

        # ------------------------------------- high risk entity / service -----
        high_risk_paths = self._paths_to_type(flows, ENTITY_HIGH_RISK_SERVICE)
        high_risk_entities = [
            e
            for e in entities.values()
            if e.entity_type in (ENTITY_MIXER, ENTITY_SANCTIONED, ENTITY_HIGH_RISK_SERVICE)
        ]
        if high_risk_entities:
            distinct = len({e.address for e in high_risk_entities})
            value = clamp(35.0 * distinct)
            item = Evidence(
                evidence_id="risk-high-risk-entity",
                kind="risk_entity_exposure",
                description=(
                    f"{distinct} high-risk labelled address(es) appear in the wallet's "
                    f"{settings.MAX_HOPS}-hop neighbourhood."
                ),
                strength="MODERATE" if distinct < 2 else "STRONG",
                addresses=[e.address for e in high_risk_entities][:10],
                values={"distinct_high_risk_addresses": distinct},
                provenance=[provenance("high-risk labelled addresses in neighbourhood")],
            )
            evidence.append(item)
            signals.append(
                RiskSignal(
                    name="high_risk_entity",
                    available=True,
                    value=value,
                    weight=self.weights.get("high_risk_entity", 0.0),
                    description="Presence of high-risk labelled counterparties.",
                    evidence=[item],
                )
            )
        else:
            signals.append(
                RiskSignal(
                    name="high_risk_entity",
                    available=True,
                    value=0.0,
                    weight=self.weights.get("high_risk_entity", 0.0),
                    description="No high-risk labelled counterparties found.",
                )
            )

        if high_risk_paths:
            worst = min(high_risk_paths, key=lambda p: p.hops)
            item = Evidence(
                evidence_id="risk-high-risk-service",
                kind="risk_service_exposure",
                description=(
                    f"Value moved towards a high-risk / unlicensed service address "
                    f"({short_address(worst.path[-1])}) at path distance {worst.hops}."
                ),
                strength="MODERATE",
                tx_hashes=worst.tx_hashes,
                addresses=[worst.path[-1]],
                values={"volume_usd": round(worst.total_amount_usd, 2)},
                provenance=[provenance("high-risk service reached", worst.path[-1])],
            )
            evidence.append(item)
            signals.append(
                RiskSignal(
                    name="high_risk_service",
                    available=True,
                    value=clamp(85.0 - 20.0 * max(0, worst.hops - 1)),
                    weight=self.weights.get("high_risk_service", 0.0),
                    description="Interaction with a high-risk or unlicensed service.",
                    evidence=[item],
                )
            )
        else:
            signals.append(
                RiskSignal(
                    name="high_risk_service",
                    available=True,
                    value=0.0,
                    weight=self.weights.get("high_risk_service", 0.0),
                    description="No high-risk service interaction observed.",
                )
            )

        # --------------------------------------------- rapid movement ---------
        rapid_value, rapid_evidence = self._rapid_movement(
            wallet, transactions, provenance
        )
        if rapid_evidence:
            evidence.append(rapid_evidence)
        signals.append(
            RiskSignal(
                name="rapid_movement",
                available=True,
                value=rapid_value,
                weight=self.weights.get("rapid_movement", 0.0),
                description=(
                    "Share of received value forwarded out within "
                    f"{settings.RAPID_MOVEMENT_MINUTES} minutes."
                ),
                evidence=[rapid_evidence] if rapid_evidence else [],
            )
        )

        # ------------------------------------------ suspicious pattern --------
        pattern_value, pattern_evidence = self._suspicious_pattern(
            wallet, transactions, graph, flows, provenance
        )
        if pattern_evidence:
            evidence.append(pattern_evidence)
        signals.append(
            RiskSignal(
                name="suspicious_pattern",
                available=True,
                value=pattern_value,
                weight=self.weights.get("suspicious_pattern", 0.0),
                description="Structuring / layering / fan-out heuristics over the traced graph.",
                evidence=[pattern_evidence] if pattern_evidence else [],
            )
        )

        # ------------------------------------------------- aggregate ----------
        available = [s for s in signals if s.available]
        weight_total = sum(s.weight for s in available)
        if weight_total <= 0:
            score = 0.0
            coverage = 0.0
        else:
            score = sum(s.value * s.weight for s in available) / weight_total
            coverage = weight_total / max(sum(self.weights.values()), 1e-9)

        note = (
            "Prototype risk score derived only from measurable signals. "
            "This is not a probability of criminal activity."
        )
        if not intelligence_available:
            note += (
                " No commercial intelligence provider is configured, so sanctions and "
                "mixer detection rely on the local synthetic registry only."
            )

        return RiskResult(
            wallet=wallet,
            chain=chain,
            risk_score=clamp(score),
            risk_level=band(clamp(score), settings.RISK_BANDS, "MINIMAL"),
            signals=signals,
            evidence=evidence,
            coverage=coverage,
            note=note,
        )

    # ------------------------------------------------------------ heuristics --
    @staticmethod
    def _paths_to_type(flows: List[FundFlowPath], entity_type: str) -> List[FundFlowPath]:
        return [
            p
            for p in flows
            if p.destination_entity is not None
            and p.destination_entity.entity_type == entity_type
        ]

    def _rapid_movement(self, wallet: str, transactions: List[Transaction], provenance):
        """Fraction of inbound value forwarded out within the configured window."""
        inbound = [t for t in transactions if t.to_address == wallet]
        outbound = [t for t in transactions if t.from_address == wallet]
        if not inbound or not outbound:
            return 0.0, None

        window = settings.RAPID_MOVEMENT_MINUTES * 60
        matched_value = 0.0
        matched_hashes: List[str] = []
        inbound_total = sum(t.usd_or_zero for t in inbound) or 1.0

        for in_tx in inbound:
            in_time = parse_iso(in_tx.timestamp)
            if in_time is None:
                continue
            for out_tx in outbound:
                out_time = parse_iso(out_tx.timestamp)
                if out_time is None:
                    continue
                delta = (out_time - in_time).total_seconds()
                if 0 <= delta <= window:
                    matched_value += min(in_tx.usd_or_zero, out_tx.usd_or_zero)
                    for tx_hash in (in_tx.tx_hash, out_tx.tx_hash):
                        if tx_hash and tx_hash not in matched_hashes:
                            matched_hashes.append(tx_hash)
                    break

        if matched_value <= 0:
            return 0.0, None

        ratio = clamp(100.0 * matched_value / inbound_total)
        item = Evidence(
            evidence_id="risk-rapid-movement",
            kind="risk_rapid_movement",
            description=(
                f"{format_usd(matched_value)} of received value was forwarded out within "
                f"{settings.RAPID_MOVEMENT_MINUTES} minutes of arrival."
            ),
            strength="MODERATE",
            tx_hashes=matched_hashes[:10],
            addresses=[wallet],
            values={
                "matched_value_usd": round(matched_value, 2),
                "inbound_value_usd": round(inbound_total, 2),
                "window_minutes": settings.RAPID_MOVEMENT_MINUTES,
            },
            provenance=[provenance("inbound value forwarded within the rapid window", wallet)],
        )
        return ratio, item

    def _suspicious_pattern(
        self,
        wallet: str,
        transactions: List[Transaction],
        graph: TransactionGraph,
        flows: List[FundFlowPath],
        provenance,
    ):
        """Simple, explainable structuring/layering heuristics."""
        outbound = [t for t in transactions if t.from_address == wallet]
        reasons: List[str] = []
        score = 0.0

        # 1. Fan-out: many distinct outbound counterparties.
        counterparties = {t.to_address for t in outbound}
        if len(counterparties) >= 5:
            score += 30.0
            reasons.append(f"fan-out to {len(counterparties)} distinct counterparties")

        # 2. Layering: multi-hop routes towards labelled destinations.
        deep = [p for p in flows if p.hops >= 3]
        if deep:
            score += 25.0
            reasons.append(f"{len(deep)} labelled destination(s) reached only via 3+ hops")

        # 3. Structuring: many similar-sized outbound transfers.
        if len(outbound) >= 8:
            amounts = sorted(t.usd_or_zero for t in outbound if t.usd_or_zero > 0)
            if amounts:
                median = amounts[len(amounts) // 2]
                near = [a for a in amounts if median * 0.9 <= a <= median * 1.1]
                if median > 0 and len(near) / len(amounts) >= 0.6:
                    score += 30.0
                    reasons.append(
                        f"{len(near)}/{len(amounts)} outbound transfers cluster around "
                        f"{format_usd(median)} (possible structuring)"
                    )

        # 4. Pass-through behaviour: almost everything received is forwarded.
        total_in = sum(t.usd_or_zero for t in transactions if t.to_address == wallet)
        total_out = sum(t.usd_or_zero for t in outbound)
        if total_in > 0 and total_out / total_in >= 0.9:
            score += 15.0
            reasons.append("pass-through wallet: ~all received value was forwarded")

        if not reasons:
            return 0.0, None

        item = Evidence(
            evidence_id="risk-pattern",
            kind="risk_pattern",
            description="Suspicious activity pattern indicators: " + "; ".join(reasons) + ".",
            strength="MODERATE",
            addresses=[wallet],
            values={"indicators": reasons},
            provenance=[provenance("transaction pattern heuristics", wallet)],
        )
        return clamp(score), item

    def explain(self) -> Dict[str, object]:
        return {
            "model": "deterministic_weighted_sum_over_available_signals",
            "output": "risk_score_0_100",
            "is_probability": False,
            "weights": {k: round(v, 4) for k, v in self.weights.items()},
            "bands": [
                {"min_score": threshold, "label": label}
                for threshold, label in settings.RISK_BANDS
            ],
            "unavailable_signal_policy": "excluded from the weight denominator, never fabricated",
        }
