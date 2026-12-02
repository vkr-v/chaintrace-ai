"""Attribution Service - the ChainTrace AI orchestrator.

Pipeline:
    validate -> fetch (provider) -> normalize -> resolve entities ->
    build graph -> trace fund flows -> score VASP candidates -> rank ->
    build evidence + provenance -> risk assessment -> optional narrative

Returns a fully populated ``InvestigationCase`` plus the SAHYOG-compatible
response dictionary.
"""

from __future__ import annotations

import time
import uuid
from typing import Any, Dict, List, Optional

from ..core.config import settings
from ..core.constants import ENTITY_UNKNOWN
from ..core.logging_config import get_logger
from ..engines.expansion_engine import ExpansionEngine, ExpansionResult
from ..engines.fund_flow_engine import FundFlowEngine
from ..engines.graph_engine import GraphEngine
from ..engines.risk_engine import RiskEngine
from ..engines.scoring_engine import ScoringEngine
from ..engines.vasp_engine import VaspEngine
from ..models.evidence import Evidence
from ..models.investigation import (
    AttributionCandidate,
    AttributionResult,
    InvestigationCase,
)
from ..providers.registry import get_data_provider, get_intelligence_provider
from ..utils.formatting import utc_now_iso
from ..utils.normalization import build_timeline, build_wallet_summary
from ..utils.validators import normalize_chain, validate_case_id, validate_max_hops, validate_wallet
from .evidence_service import EvidenceService
from .transaction_service import TransactionService, WalletDataset

log = get_logger("services.attribution")


class _DatasetView:
    """Adapts an ``ExpansionResult`` to the ``WalletDataset`` surface.

    The rest of the pipeline already consumed a WalletDataset. Rather than
    rewrite every consumer, the multi-hop result is presented through the same
    attribute names, with the subject-wallet summary rebuilt from the merged
    transaction set so totals reflect the whole traced graph.
    """

    def __init__(self, wallet: str, chain: str, expansion: ExpansionResult) -> None:
        self._expansion = expansion
        self.wallet = wallet
        self.chain = chain
        self.transactions = expansion.transactions
        self.provider = expansion.provider
        self.source = expansion.source
        self.data_origin = expansion.data_origin
        self.provider_state = expansion.provider_state
        self.provider_message = expansion.provider_message
        self.warnings = list(expansion.warnings)
        self.fell_back_to_mock = expansion.fell_back_to_mock
        self.provider_meta = dict(expansion.provider_meta)
        self.cache_hit = expansion.stats.fetches_from_cache > 0
        self.summary = build_wallet_summary(
            wallet, chain, expansion.transactions, expansion.provider, expansion.data_origin
        )

    @property
    def is_empty(self) -> bool:
        return not self.transactions

    @property
    def stats(self):
        return self._expansion.stats

# Singletons: the registry file is parsed once per process.
_vasp_engine: Optional[VaspEngine] = None


def get_vasp_engine() -> VaspEngine:
    global _vasp_engine
    if _vasp_engine is None:
        _vasp_engine = VaspEngine()
    return _vasp_engine


class AttributionService:
    """End-to-end investigation orchestration."""

    def __init__(
        self,
        transaction_service: Optional[TransactionService] = None,
        vasp_engine: Optional[VaspEngine] = None,
        graph_engine: Optional[GraphEngine] = None,
        fund_flow_engine: Optional[FundFlowEngine] = None,
        scoring_engine: Optional[ScoringEngine] = None,
        risk_engine: Optional[RiskEngine] = None,
        expansion_engine: Optional[ExpansionEngine] = None,
    ) -> None:
        self.transactions = transaction_service or TransactionService()
        self.expansion = expansion_engine or ExpansionEngine()
        self.vasps = vasp_engine or get_vasp_engine()
        self.graphs = graph_engine or GraphEngine()
        self.flows = fund_flow_engine or FundFlowEngine()
        self.scoring = scoring_engine or ScoringEngine()
        self.risk = risk_engine or RiskEngine()

    # ------------------------------------------------------------- analysis --
    async def analyze(
        self,
        case_id: str,
        wallet: str,
        chain: str = "ethereum",
        max_hops: Optional[int] = None,
        use_cache: bool = True,
    ) -> InvestigationCase:
        started = time.perf_counter()
        requested_at = utc_now_iso()

        case_id = validate_case_id(case_id)
        chain = normalize_chain(chain)
        wallet = validate_wallet(wallet, chain)
        hops = validate_max_hops(max_hops, settings.MAX_HOPS)

        # Bounded recursive multi-hop acquisition (Phase 1). Hop 0 is the
        # subject wallet; deeper hops fetch selected counterparties so a real 3-hop
        # path can be discovered rather than only inferred from one fetch.
        expansion: ExpansionResult = await self.expansion.expand(
            subject=wallet,
            chain=chain,
            max_hops=hops,
            fetcher=lambda address, chain_, cache: self.transactions.fetch_wallet_dataset(
                address, chain_, use_cache=cache
            ),
            entity_lookup=self.vasps.lookup,
            use_cache=use_cache,
        )
        dataset = _DatasetView(wallet, chain, expansion)
        warnings = list(expansion.warnings)

        case = InvestigationCase(
            case_id=case_id,
            wallet=wallet,
            chain=chain,
            requested_at=requested_at,
            completed_at=requested_at,
            provider=dataset.provider,
            data_origin=dataset.data_origin,
            analysis_id=f"ANL-{uuid.uuid4().hex[:12].upper()}",
            wallet_summary=dataset.summary.to_dict() if dataset.summary else {},
            warnings=warnings,
        )

        # ---- empty history: report honestly instead of inventing an answer ---
        if dataset.is_empty:
            warnings.append(
                "EMPTY_WALLET_HISTORY: the active provider returned no transactions "
                "for this address, so no attribution or risk analysis is possible."
            )
            case.attribution = AttributionResult(
                wallet=wallet,
                chain=chain,
                attribution_found=False,
                reason=(
                    "NO_DATA: no transaction history was available from provider "
                    f"'{dataset.provider}' ({dataset.provider_state})."
                ),
                weights_used={k: round(v, 4) for k, v in self.scoring.weights.items()},
            )
            case.risk = self.risk.assess(
                wallet=wallet,
                chain=chain,
                transactions=[],
                graph=self.graphs.build(wallet, chain, [], {}),
                entities={},
                flows=[],
                provider=dataset.provider,
                data_origin=dataset.data_origin,
                intelligence_available=False,
            )
            case.graph = {"subject": wallet, "chain": chain, "nodes": [], "edges": [],
                          "node_count": 0, "edge_count": 0}
            case.expansion = expansion.stats.to_dict()
            case.narrative = (
                f"No blockchain activity was available for {wallet} on {chain} via provider "
                f"'{dataset.provider}'. No VASP association can be asserted."
            )
            case.completed_at = utc_now_iso()
            case.duration_ms = int((time.perf_counter() - started) * 1000)
            return case

        # ---------------------------------------------------- entity resolve --
        intelligence_provider = get_intelligence_provider()
        addresses = {wallet}
        for tx in dataset.transactions:
            addresses.add(tx.from_address)
            addresses.add(tx.to_address)

        entities = await self.vasps.resolve_entities(
            addresses,
            chain,
            intelligence_provider=intelligence_provider,
            subject=wallet,
        )

        # ------------------------------------------------------------ graph ---
        graph = self.graphs.build(wallet, chain, dataset.transactions, entities)

        # -------------------------------------------------------- fund flow ---
        traced = self.flows.trace_to_labelled(graph, max_hops=hops)
        grouped = self.flows.aggregate_by_vasp(traced)

        # ------------------------------------------------------- attribution --
        candidates: List[AttributionCandidate] = []
        for vasp_id, paths in grouped.items():
            vasp = self.vasps.get_vasp(vasp_id)
            candidates.append(
                self.scoring.score_candidate(
                    vasp_id=vasp_id,
                    vasp_name=vasp.name if vasp else vasp_id,
                    category=vasp.category if vasp else "unknown",
                    paths=paths,
                    max_hops=hops,
                )
            )
        attribution = self.scoring.rank(wallet, chain, candidates)

        # --------------------------------------------------------- evidence ---
        evidence_service = EvidenceService(
            provider=dataset.provider,
            data_origin=dataset.data_origin,
            source=dataset.source,
        )
        tx_index = {tx.tx_hash: tx for tx in dataset.transactions if tx.tx_hash}
        all_evidence: List[Evidence] = []
        for candidate in attribution.candidates:
            items = evidence_service.build_for_candidate(candidate, graph, tx_index)
            candidate.evidence = items
            candidate.provenance = evidence_service.collect_provenance(items)
            all_evidence.extend(items)

        if not attribution.candidates:
            all_evidence.append(
                Evidence(
                    evidence_id="no-vasp-match",
                    kind="no_attribution",
                    description=(
                        f"No VASP-associated address was reached within {hops} hop(s) using the "
                        f"local registry ({self.vasps.registry_summary()['vasp_count']} VASPs) "
                        "and any configured intelligence provider."
                    ),
                    strength="INFORMATIONAL",
                    provenance=[
                        evidence_service.provenance(
                            "exhaustive BFS over the traced graph found no labelled VASP destination"
                        )
                    ],
                )
            )

        # ------------------------------------------------------------- risk ---
        risk = self.risk.assess(
            wallet=wallet,
            chain=chain,
            transactions=dataset.transactions,
            graph=graph,
            entities=entities,
            flows=traced,
            provider=dataset.provider,
            data_origin=dataset.data_origin,
            intelligence_available=intelligence_provider is not None,
        )
        all_evidence.extend(risk.evidence)

        # ------------------------------------------------------- assemble -----
        case.attribution = attribution
        case.risk = risk
        case.graph = self.graphs.to_ui_graph(graph)
        case.expansion = expansion.stats.to_dict()
        case.valuation_coverage = self._valuation_coverage(dataset.transactions)
        case.timeline = build_timeline(dataset.transactions)
        case.evidence = all_evidence
        case.provenance = evidence_service.collect_provenance(all_evidence)
        case.narrative = self.build_narrative(case, dataset, len(entities))
        case.completed_at = utc_now_iso()
        case.duration_ms = int((time.perf_counter() - started) * 1000)

        log.info(
            "Analysis %s complete: case=%s wallet=%s nearest=%s score=%s risk=%s (%d ms)",
            case.analysis_id,
            case_id,
            wallet,
            attribution.nearest_vasp.vasp_name if attribution.nearest_vasp else "NONE",
            round(attribution.nearest_vasp.score, 1) if attribution.nearest_vasp else "-",
            round(risk.risk_score, 1),
            case.duration_ms,
        )
        return case

    @staticmethod
    def _valuation_coverage(transactions: List[Any]) -> Dict[str, Any]:
        """Report USD pricing coverage honestly, per token where it is missing."""
        total = len(transactions)
        if not total:
            return {"records": 0, "priced": 0, "unpriced": 0, "ratio": 0.0,
                    "status": "NO_DATA", "unpriced_tokens": []}
        unpriced = [t for t in transactions if not t.usd_available]
        proxy = sum(1 for t in transactions if t.valuation_status == "PROXY_CURRENT")
        tokens: Dict[str, int] = {}
        for tx in unpriced:
            tokens[tx.token] = tokens.get(tx.token, 0) + 1
        priced = total - len(unpriced)
        return {
            "records": total,
            "priced": priced,
            "unpriced": len(unpriced),
            "proxy_priced": proxy,
            "ratio": round(priced / total, 4),
            "status": (
                "UNAVAILABLE" if priced == 0
                else ("PARTIAL" if unpriced else "AVAILABLE")
            ),
            "unpriced_tokens": [
                {"token": token, "transfers": count}
                for token, count in sorted(tokens.items(), key=lambda kv: -kv[1])[:10]
            ],
            "note": (
                "Transfers without a USD price contribute no USD value to volume "
                "features. Their token amounts are preserved."
            ),
        }

    # ------------------------------------------------------------ narrative --
    @staticmethod
    def build_narrative(
        case: InvestigationCase, dataset: WalletDataset, entity_count: int
    ) -> str:
        """Deterministic template narrative (no LLM required).

        An LLM may later rewrite this text, but it must never change the score.
        """
        attribution = case.attribution
        risk = case.risk
        lines: List[str] = []
        lines.append(
            f"Case {case.case_id}: wallet {case.wallet} on {case.chain} was analysed using "
            f"{len(dataset.transactions)} normalized transaction(s) from provider "
            f"'{dataset.provider}' ({dataset.data_origin})."
        )
        if attribution and attribution.attribution_found and attribution.nearest_vasp:
            top = attribution.nearest_vasp
            lines.append(
                f"The strongest VASP association is {top.vasp_name} with an attribution score of "
                f"{top.score:.0f}/100 ({top.strength}), based on a {top.association} relationship "
                f"at path distance {top.path_distance}, {top.relevant_tx_count} relevant "
                f"interaction(s) and {top.relevant_volume_usd:,.0f} in relevant value."
            )
            others = [c for c in attribution.candidates[1:4]]
            if others:
                alternatives = ", ".join(f"{c.vasp_name} {c.score:.0f}" for c in others)
                lines.append(f"Alternative VASP associations considered: {alternatives}.")
        else:
            lines.append(
                "No strong VASP association was identified. "
                + (attribution.reason if attribution else "")
            )
        if risk:
            lines.append(
                f"Observed activity carries a prototype risk score of {risk.risk_score:.0f}/100 "
                f"({risk.risk_level}); signal coverage {risk.coverage * 100:.0f}%."
            )
        lines.append(settings.DISCLAIMER)
        return " ".join(lines)

    # -------------------------------------------------- response building ----
    def to_sahyog_response(
        self, case: InvestigationCase, include_graph: bool = True
    ) -> Dict[str, Any]:
        """SAHYOG-compatible API response contract."""
        attribution = case.attribution
        nearest = attribution.nearest_vasp if attribution else None
        registry = self.vasps.registry_summary()
        intelligence = get_intelligence_provider()
        live_data = case.data_origin == "LIVE_PROVIDER"

        response: Dict[str, Any] = {
            # --- SAHYOG core contract fields ---
            "case_id": case.case_id,
            "wallet": case.wallet,
            "chain": case.chain,
            "nearest_vasp": nearest.vasp_name if nearest else None,
            "attribution_score": round(nearest.score, 1) if nearest else 0.0,
            "attribution_strength": nearest.strength if nearest else "NONE",
            "risk_score": round(case.risk.risk_score, 1) if case.risk else 0.0,
            "risk_level": case.risk.risk_level if case.risk else "UNKNOWN",
            "path_distance": nearest.path_distance if nearest else None,
            "association_type": nearest.association if nearest else None,
            "attribution_found": bool(attribution and attribution.attribution_found),
            "attribution_reason": attribution.reason if attribution else "",
            "alternatives": [
                {
                    "vasp": c.vasp_name,
                    "score": round(c.score, 1),
                    "strength": c.strength,
                    "association": c.association,
                    "path_distance": c.path_distance,
                }
                for c in (attribution.candidates[1:] if attribution else [])
            ],
            "vasp_ranking": [
                {
                    "rank": index + 1,
                    "vasp": c.vasp_name,
                    "vasp_id": c.vasp_id,
                    "score": round(c.score, 1),
                    "strength": c.strength,
                    "association": c.association,
                    "path_distance": c.path_distance,
                    "relevant_tx_count": c.relevant_tx_count,
                    "relevant_volume_usd": round(c.relevant_volume_usd, 2),
                    "features": {k: round(v, 1) for k, v in c.features.items()},
                    "best_path": c.best_path.to_dict() if c.best_path else None,
                }
                for index, c in enumerate(attribution.candidates if attribution else [])
            ],
            "evidence": [e.to_dict() for e in case.evidence],
            "source_provenance": [p.to_dict() for p in case.provenance],
            # --- ChainTrace extensions ---
            "analysis_id": case.analysis_id,
            "requested_at": case.requested_at,
            "completed_at": case.completed_at,
            "duration_ms": case.duration_ms,
            "wallet_summary": case.wallet_summary,
            "timeline": case.timeline,
            "risk_detail": case.risk.to_dict() if case.risk else None,
            "attribution_detail": attribution.to_dict() if attribution else None,
            "narrative": case.narrative,
            "warnings": case.warnings,
            # Bounded recursive tracing audit: how many hops were actually
            # fetched, how many provider calls it cost, and every limit that
            # terminated expansion early.
            "expansion": case.expansion,
            # Phase 3: how much of the traced value could actually be priced.
            # A low ratio means USD figures below are partial, not that little
            # value moved.
            "valuation_coverage": case.valuation_coverage,
            "tracing_depth": {
                "requested_max_hops": case.expansion.get("requested_max_hops"),
                "reached_hop": case.expansion.get("reached_hop"),
                "addresses_fetched": len(case.expansion.get("addresses_fetched") or []),
                "truncated": case.expansion.get("truncated", False),
                "truncation_reasons": case.expansion.get("truncation_reasons", []),
            },
            "provider": {
                "name": case.provider,
                "data_origin": case.data_origin,
                "is_synthetic": case.data_origin != "LIVE_PROVIDER",
            },
            # Live mode requires real transactions AND a real address registry.
            # Both halves are reported so a demo can never be mistaken for live.
            "live_mode": {
                "enabled": bool(live_data and registry["is_live"]),
                "blockchain_data": "LIVE" if live_data else "SYNTHETIC",
                "address_registry": registry["data_origin"],
                "intelligence_provider": intelligence.name if intelligence else None,
                "realtime_attribution": intelligence is not None,
            },
            "scoring_model": self.scoring.explain(),
            "risk_model": self.risk.explain(),
            "registry": {
                "vasp_count": registry["vasp_count"],
                "indexed_addresses": registry["indexed_addresses"],
                "data_origin": registry["data_origin"],
                "is_live": registry["is_live"],
                "files": registry["registry_files"],
                "comprehensive": False,
            },
            "disclaimer": settings.DISCLAIMER,
            "ownership_claim": False,
            "result_type": "INVESTIGATIVE_LEAD",
        }
        if include_graph:
            response["graph"] = case.graph
        return response
