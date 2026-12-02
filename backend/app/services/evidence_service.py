"""Evidence Service.

Turns computed attribution facts into explainable evidence items with honest
provenance (provider, source, tx hash, timestamps, reason, data origin).
Evidence always links back to real normalized transaction objects.
"""

from __future__ import annotations

from typing import Dict, List, Optional

from ..core.constants import ASSOCIATION_DIRECT
from ..models.evidence import Evidence, SourceProvenance
from ..models.graph import TransactionGraph
from ..models.investigation import AttributionCandidate
from ..models.transaction import Transaction
from ..utils.formatting import format_usd, short_address, utc_now_iso


class EvidenceService:
    """Builds evidence + provenance for attribution candidates."""

    def __init__(self, provider: str, data_origin: str, source: str) -> None:
        self.provider = provider
        self.data_origin = data_origin
        self.source = source
        self.retrieved_at = utc_now_iso()

    # ------------------------------------------------------------ provenance -
    def provenance(
        self,
        reason: str,
        address: Optional[str] = None,
        tx_hash: Optional[str] = None,
        observed_at: Optional[str] = None,
        source: Optional[str] = None,
    ) -> SourceProvenance:
        return SourceProvenance(
            provider=self.provider,
            source=source or self.source,
            address=address,
            tx_hash=tx_hash,
            observed_at=observed_at,
            retrieved_at=self.retrieved_at,
            reason=reason,
            data_origin=self.data_origin,
        )

    # -------------------------------------------------------------- evidence -
    def build_for_candidate(
        self,
        candidate: AttributionCandidate,
        graph: TransactionGraph,
        tx_index: Dict[str, Transaction],
    ) -> List[Evidence]:
        evidence: List[Evidence] = []
        path = candidate.best_path
        if path is None:
            return evidence

        destination = path.path[-1]
        entity = path.destination_entity
        entity_source = entity.source if entity else self.source
        entity_confidence = entity.confidence if entity else 0.0

        # 1. Association type / path distance.
        route_text = " -> ".join(
            label if label != node else short_address(node)
            for node, label in zip(path.path, path.path_labels)
        )
        evidence.append(
            Evidence(
                evidence_id=f"{candidate.vasp_id}-path",
                kind="fund_flow_path",
                description=(
                    f"{'Direct' if path.association.startswith(ASSOCIATION_DIRECT) else 'Indirect'} "
                    f"fund-flow relationship to {candidate.vasp_name}-associated infrastructure "
                    f"at path distance {path.hops}: {route_text}."
                ),
                strength="STRONG" if path.hops <= 1 else ("MODERATE" if path.hops == 2 else "WEAK"),
                related_vasp=candidate.vasp_name,
                tx_hashes=path.tx_hashes,
                addresses=path.path,
                values={
                    "path_distance": path.hops,
                    "association": path.association,
                    "first_observed": path.first_timestamp,
                    "last_observed": path.last_timestamp,
                },
                provenance=[
                    self.provenance(
                        "shortest traced fund-flow path to a labelled destination",
                        address=destination,
                        observed_at=path.first_timestamp,
                    )
                ],
            )
        )

        # 2. Entity label evidence (registry / intelligence provider).
        if entity is not None:
            evidence.append(
                Evidence(
                    evidence_id=f"{candidate.vasp_id}-entity",
                    kind="entity_label",
                    description=(
                        f"Destination address {short_address(destination)} is labelled "
                        f"'{entity.name}' ({entity.entity_type}) by {entity_source} with "
                        f"source confidence {entity_confidence:.2f}."
                    ),
                    strength="STRONG" if entity_confidence >= 0.8 else "MODERATE",
                    related_vasp=candidate.vasp_name,
                    addresses=[destination],
                    values={
                        "entity_type": entity.entity_type,
                        "label_source": entity_source,
                        "source_confidence": round(entity_confidence, 3),
                        "tags": entity.tags,
                    },
                    provenance=[
                        self.provenance(
                            "address label from the entity registry",
                            address=destination,
                            source=entity_source,
                        )
                    ],
                )
            )

        # 3. Interaction volume / frequency evidence.
        evidence.append(
            Evidence(
                evidence_id=f"{candidate.vasp_id}-activity",
                kind="interaction_activity",
                description=(
                    f"{candidate.relevant_tx_count} relevant interaction(s) carrying "
                    f"{format_usd(candidate.relevant_volume_usd)} of relevant value along "
                    f"paths towards {candidate.vasp_name}-associated addresses."
                ),
                strength="MODERATE",
                related_vasp=candidate.vasp_name,
                tx_hashes=path.tx_hashes,
                values={
                    "relevant_tx_count": candidate.relevant_tx_count,
                    "relevant_volume_usd": round(candidate.relevant_volume_usd, 2),
                },
                provenance=[
                    self.provenance(
                        "aggregated from normalized transactions along traced paths",
                        address=destination,
                    )
                ],
            )
        )

        # 4. Supporting transactions (real normalized objects).
        supporting = []
        for tx_hash in path.tx_hashes[:5]:
            tx = tx_index.get(tx_hash)
            if tx is None:
                continue
            supporting.append(
                {
                    "tx_hash": tx.tx_hash,
                    "from_address": tx.from_address,
                    "to_address": tx.to_address,
                    "token": tx.token,
                    "amount": tx.amount,
                    "amount_usd": (
                        None if tx.amount_usd is None else round(tx.amount_usd, 2)
                    ),
                    "valuation_status": tx.valuation_status,
                    "timestamp": tx.timestamp,
                    "block_number": tx.block_number,
                }
            )
        if supporting:
            evidence.append(
                Evidence(
                    evidence_id=f"{candidate.vasp_id}-transactions",
                    kind="supporting_transactions",
                    description=(
                        f"{len(supporting)} supporting transaction(s) evidencing the traced "
                        f"path to {candidate.vasp_name}-associated infrastructure."
                    ),
                    strength="STRONG" if path.hops <= 1 else "MODERATE",
                    related_vasp=candidate.vasp_name,
                    tx_hashes=[t["tx_hash"] for t in supporting],
                    values={"transactions": supporting},
                    provenance=[
                        self.provenance(
                            "normalized transaction record",
                            tx_hash=t["tx_hash"],
                            observed_at=t["timestamp"],
                        )
                        for t in supporting
                    ],
                )
            )

        # 5. Feature breakdown (explainability of the score).
        evidence.append(
            Evidence(
                evidence_id=f"{candidate.vasp_id}-score-breakdown",
                kind="score_breakdown",
                description=(
                    f"Attribution score {candidate.score:.1f}/100 ({candidate.strength}) computed "
                    "as a deterministic weighted sum of normalized features."
                ),
                strength="INFORMATIONAL",
                related_vasp=candidate.vasp_name,
                values={
                    "features": {k: round(v, 1) for k, v in candidate.features.items()},
                    "weighted_contributions": {
                        k: round(v, 2) for k, v in candidate.weighted_contributions.items()
                    },
                },
                provenance=[
                    self.provenance(
                        "ChainTrace AI attribution scoring engine (deterministic)",
                        source="chaintrace_scoring_engine",
                    )
                ],
            )
        )
        return evidence

    @staticmethod
    def collect_provenance(evidence: List[Evidence]) -> List[SourceProvenance]:
        seen = set()
        collected: List[SourceProvenance] = []
        for item in evidence:
            for provenance in item.provenance:
                key = (
                    provenance.provider,
                    provenance.source,
                    provenance.address,
                    provenance.tx_hash,
                    provenance.reason,
                )
                if key in seen:
                    continue
                seen.add(key)
                collected.append(provenance)
        return collected
