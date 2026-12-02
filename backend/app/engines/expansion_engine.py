"""Expansion Engine — bounded recursive multi-hop live tracing (Phase 1).

Problem this solves: the graph engine always supported multiple hops, but data
acquisition only ever fetched the subject wallet. A 3-hop path could therefore
only be found if it happened to be visible inside the subject's own transaction
list. Real fund-flow tracing needs to fetch the counterparties too.

Algorithm — bounded BFS over provider fetches:

    hop 0: fetch(subject)
    hop 1: pick the top-N counterparties by relevance, fetch each
    hop 2: repeat from the addresses discovered at hop 1
    ...   until max_hops, or any budget is exhausted

Every one of these is a hard stop, and the reason is always reported rather
than silently applied:

    max_hops                 traversal depth
    MAX_NODES                distinct addresses in the graph
    MAX_EDGES                distinct directed relationships
    MAX_EXPANSION_FETCHES    provider calls per analysis (quota guard)
    MAX_TX_PER_NODE          transactions kept per fetched address
    MAX_EXPAND_PER_HOP       counterparties expanded per hop
    EXPANSION_BUDGET_SECONDS wall-clock budget

Safety properties:
  * cycle-safe: an address is fetched at most once (``fetched`` set)
  * duplicate-safe: transactions are deduplicated on an identity key
  * failure-safe: a failed fetch degrades to a warning, never an exception
  * terminating: the frontier is finite and every loop decrements a budget
  * never fetches the whole chain: expansion is relevance-ordered and capped

Relevance ordering matters: with only ~8 fetches per hop we must spend them on
the counterparties most likely to lead to a VASP. Already-labelled addresses are
therefore deprioritised (we already know what they are) and unlabelled
high-volume counterparties are expanded first.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set, Tuple

from ..core.config import settings
from ..core.constants import (
    DATA_SYNTHETIC,
    ENTITY_UNKNOWN,
    RETRIEVAL_CACHE,
    RETRIEVAL_PROVIDER,
    TRUNCATED_EDGE_LIMIT,
    TRUNCATED_FETCH_LIMIT,
    TRUNCATED_HOP_LIMIT,
    TRUNCATED_NODE_LIMIT,
    TRUNCATED_TIME_LIMIT,
)
from ..core.logging_config import get_logger
from ..models.entity import Entity
from ..models.transaction import Transaction
from ..utils.formatting import safe_float

log = get_logger("engines.expansion")


def transaction_identity(tx: Transaction) -> Tuple[str, str, str, str, int, str]:
    """Identity key for de-duplication.

    A single transaction hash can legitimately contain several distinct value
    transfers (one native + several ERC-20 movements), and the same transfer is
    frequently returned again when a counterparty is fetched. The key therefore
    includes the leg details, not just the hash.
    """
    return (
        (tx.tx_hash or "").lower(),
        tx.from_address,
        tx.to_address,
        (tx.token or "").upper(),
        int(tx.block_number or 0),
        f"{safe_float(tx.amount):.18f}",
    )


@dataclass
class ExpansionStats:
    """Auditable record of what the expansion actually did."""

    enabled: bool = True
    requested_max_hops: int = 0
    reached_hop: int = 0
    fetches_attempted: int = 0
    fetches_succeeded: int = 0
    fetches_failed: int = 0
    fetches_from_cache: int = 0
    addresses_fetched: List[str] = field(default_factory=list)
    transactions_total: int = 0
    transactions_deduplicated: int = 0
    nodes_discovered: int = 0
    truncated: bool = False
    truncation_reasons: List[str] = field(default_factory=list)
    per_hop: List[Dict[str, Any]] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    duration_ms: int = 0
    limits: Dict[str, Any] = field(default_factory=dict)

    def note_truncation(self, reason: str) -> None:
        self.truncated = True
        if reason not in self.truncation_reasons:
            self.truncation_reasons.append(reason)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "enabled": self.enabled,
            "requested_max_hops": self.requested_max_hops,
            "reached_hop": self.reached_hop,
            "fetches": {
                "attempted": self.fetches_attempted,
                "succeeded": self.fetches_succeeded,
                "failed": self.fetches_failed,
                "from_cache": self.fetches_from_cache,
            },
            "addresses_fetched": self.addresses_fetched,
            "transactions": {
                "kept": self.transactions_total,
                "duplicates_discarded": self.transactions_deduplicated,
            },
            "nodes_discovered": self.nodes_discovered,
            "truncated": self.truncated,
            "truncation_reasons": self.truncation_reasons,
            "per_hop": self.per_hop,
            "warnings": self.warnings,
            "duration_ms": self.duration_ms,
            "limits": self.limits,
        }


@dataclass
class ExpansionResult:
    """Merged, deduplicated transaction set plus its audit trail."""

    subject: str
    chain: str
    transactions: List[Transaction] = field(default_factory=list)
    stats: ExpansionStats = field(default_factory=ExpansionStats)
    provider: str = "mock"
    data_origin: str = DATA_SYNTHETIC
    source: str = "unknown"
    provider_meta: Dict[str, Any] = field(default_factory=dict)
    fell_back_to_mock: bool = False
    provider_state: str = "OK"
    provider_message: str = ""

    @property
    def is_empty(self) -> bool:
        return not self.transactions

    @property
    def warnings(self) -> List[str]:
        return self.stats.warnings


class ExpansionEngine:
    """Bounded recursive multi-hop data acquisition.

    Depends only on a fetcher callable, so it is trivially testable with a fake
    provider and never needs a network in tests:

        async def fetcher(address, chain, use_cache) -> WalletDataset
    """

    def __init__(
        self,
        max_nodes: Optional[int] = None,
        max_edges: Optional[int] = None,
        max_tx_per_node: Optional[int] = None,
        max_fetches: Optional[int] = None,
        max_expand_per_hop: Optional[int] = None,
        budget_seconds: Optional[float] = None,
        min_volume_usd: Optional[float] = None,
    ) -> None:
        self.max_nodes = max_nodes if max_nodes is not None else settings.MAX_NODES
        self.max_edges = max_edges if max_edges is not None else settings.MAX_EDGES
        self.max_tx_per_node = (
            max_tx_per_node if max_tx_per_node is not None else settings.MAX_TX_PER_NODE
        )
        self.max_fetches = (
            max_fetches if max_fetches is not None else settings.MAX_EXPANSION_FETCHES
        )
        self.max_expand_per_hop = (
            max_expand_per_hop
            if max_expand_per_hop is not None
            else settings.MAX_EXPAND_PER_HOP
        )
        self.budget_seconds = (
            budget_seconds if budget_seconds is not None else settings.EXPANSION_BUDGET_SECONDS
        )
        self.min_volume_usd = (
            min_volume_usd if min_volume_usd is not None else settings.EXPANSION_MIN_VOLUME_USD
        )

    def limits(self) -> Dict[str, Any]:
        return {
            "max_nodes": self.max_nodes,
            "max_edges": self.max_edges,
            "max_tx_per_node": self.max_tx_per_node,
            "max_fetches": self.max_fetches,
            "max_expand_per_hop": self.max_expand_per_hop,
            "budget_seconds": self.budget_seconds,
            "min_volume_usd": self.min_volume_usd,
        }

    # ------------------------------------------------------------- expansion --
    async def expand(
        self,
        subject: str,
        chain: str,
        max_hops: int,
        fetcher,
        entity_lookup=None,
        use_cache: bool = True,
        enabled: Optional[bool] = None,
    ) -> ExpansionResult:
        """Run bounded BFS expansion and return the merged transaction set.

        ``fetcher(address, chain, use_cache)`` must return a ``WalletDataset``-like
        object exposing: transactions, provider, data_origin, source,
        provider_state, provider_message, cache_hit, warnings, fell_back_to_mock,
        provider_meta.

        ``entity_lookup(address, chain) -> Optional[Entity]`` is optional and only
        used to deprioritise already-labelled addresses when choosing what to
        expand.
        """
        started = time.perf_counter()
        subject = (subject or "").lower()
        expansion_on = settings.EXPANSION_ENABLED if enabled is None else enabled
        effective_hops = max(1, int(max_hops or 1))

        stats = ExpansionStats(
            enabled=bool(expansion_on),
            requested_max_hops=effective_hops,
            limits=self.limits(),
        )

        result = ExpansionResult(subject=subject, chain=chain, stats=stats)

        seen_tx: Set[Tuple[str, str, str, str, int, str]] = set()
        merged: List[Transaction] = []
        nodes: Set[str] = {subject}
        edges: Set[Tuple[str, str]] = set()
        fetched: Set[str] = set()

        # hop -> addresses to fetch at that hop
        frontier: List[str] = [subject]
        first_dataset = None

        for hop in range(0, effective_hops):
            if not frontier:
                break
            if hop > 0 and not expansion_on:
                stats.note_truncation("EXPANSION_DISABLED")
                break

            hop_record: Dict[str, Any] = {
                "hop": hop,
                "candidates": len(frontier),
                "fetched": 0,
                "failed": 0,
                "new_transactions": 0,
                "new_nodes": 0,
            }
            next_candidates: List[str] = []

            for address in frontier:
                if address in fetched:
                    continue
                if stats.fetches_attempted >= self.max_fetches:
                    stats.note_truncation(TRUNCATED_FETCH_LIMIT)
                    break
                # The subject fetch is never skipped: an exhausted time budget
                # must degrade to a 1-hop result, not to no result at all.
                if hop > 0 and (time.perf_counter() - started) > self.budget_seconds:
                    stats.note_truncation(TRUNCATED_TIME_LIMIT)
                    break

                fetched.add(address)
                stats.fetches_attempted += 1
                hop_record["fetched"] += 1

                try:
                    dataset = await fetcher(address, chain, use_cache)
                except Exception as exc:  # pragma: no cover - defensive
                    stats.fetches_failed += 1
                    hop_record["failed"] += 1
                    stats.warnings.append(
                        f"Fetch failed for {address} at hop {hop}: {exc}. "
                        "Expansion continued with the data already collected."
                    )
                    log.warning("Expansion fetch raised for %s: %s", address, exc)
                    continue

                if hop == 0:
                    first_dataset = dataset
                    result.provider = getattr(dataset, "provider", result.provider)
                    result.data_origin = getattr(dataset, "data_origin", result.data_origin)
                    result.source = getattr(dataset, "source", result.source)
                    result.provider_state = getattr(dataset, "provider_state", "OK")
                    result.provider_message = getattr(dataset, "provider_message", "")
                    result.provider_meta = dict(getattr(dataset, "provider_meta", {}) or {})
                    result.fell_back_to_mock = bool(
                        getattr(dataset, "fell_back_to_mock", False)
                    )
                    for warning in getattr(dataset, "warnings", []) or []:
                        if warning not in stats.warnings:
                            stats.warnings.append(warning)

                if getattr(dataset, "cache_hit", False):
                    stats.fetches_from_cache += 1

                transactions = list(getattr(dataset, "transactions", []) or [])
                state = getattr(dataset, "provider_state", "OK")
                if not transactions:
                    if hop > 0 and state not in ("OK", "NO_DATA"):
                        stats.warnings.append(
                            f"Hop {hop} fetch for {address} returned {state}; "
                            "that branch is incomplete."
                        )
                    continue

                stats.fetches_succeeded += 1

                # Per-node cap. Ordering is by USD value, then by token amount so
                # that UNPRICED transfers are not all pushed to the bottom: sorting
                # purely on USD would systematically discard every transfer we
                # could not price, biasing the traced set toward priced tokens and
                # making coverage look better than it is.
                if len(transactions) > self.max_tx_per_node:
                    transactions.sort(
                        key=lambda t: (t.usd_or_zero, safe_float(t.amount)), reverse=True
                    )
                    kept = transactions[: self.max_tx_per_node]
                    if any(not t.usd_available for t in transactions) and all(
                        t.usd_available for t in kept
                    ):
                        # Every dropped record was unpriced: say so explicitly.
                        stats.warnings.append(
                            f"Per-node cap on {address} dropped only unpriced "
                            "transfers; USD coverage for this branch is overstated."
                        )
                    transactions = kept
                    stats.note_truncation("TX_PER_NODE_LIMIT")

                retrieval = (
                    RETRIEVAL_CACHE
                    if getattr(dataset, "cache_hit", False)
                    else RETRIEVAL_PROVIDER
                )

                node_limit_hit = False
                edge_limit_hit = False

                for tx in transactions:
                    identity = transaction_identity(tx)
                    if identity in seen_tx:
                        stats.transactions_deduplicated += 1
                        continue

                    edge = (tx.from_address, tx.to_address)
                    new_nodes = {tx.from_address, tx.to_address} - nodes

                    if len(nodes | new_nodes) > self.max_nodes:
                        node_limit_hit = True
                        continue
                    if edge not in edges and (len(edges) + 1) > self.max_edges:
                        edge_limit_hit = True
                        continue

                    # Stamp retrieval provenance for this copy of the record.
                    tx.retrieval = retrieval
                    tx.fetched_for = address
                    tx.fetch_hop = hop
                    if tx.source is None:
                        tx.source = getattr(dataset, "source", None)
                    # ``direction`` is relative to the subject wallet, not the
                    # address that happened to be fetched.
                    if tx.from_address == subject:
                        tx.direction = "out"
                    elif tx.to_address == subject:
                        tx.direction = "in"
                    else:
                        tx.direction = None

                    seen_tx.add(identity)
                    merged.append(tx)
                    nodes |= new_nodes
                    edges.add(edge)
                    hop_record["new_transactions"] += 1
                    hop_record["new_nodes"] += len(new_nodes)
                    next_candidates.extend(new_nodes)

                if node_limit_hit:
                    stats.note_truncation(TRUNCATED_NODE_LIMIT)
                if edge_limit_hit:
                    stats.note_truncation(TRUNCATED_EDGE_LIMIT)

            stats.reached_hop = hop
            stats.per_hop.append(hop_record)

            if stats.truncated and any(
                reason in stats.truncation_reasons
                for reason in (TRUNCATED_FETCH_LIMIT, TRUNCATED_TIME_LIMIT)
            ):
                break

            frontier = self._select_frontier(
                candidates=next_candidates,
                merged=merged,
                fetched=fetched,
                subject=subject,
                chain=chain,
                entity_lookup=entity_lookup,
            )
            if frontier and (hop + 1) >= effective_hops:
                stats.note_truncation(TRUNCATED_HOP_LIMIT)

        merged.sort(key=lambda t: t.timestamp or "")
        stats.transactions_total = len(merged)
        stats.nodes_discovered = len(nodes)
        stats.addresses_fetched = sorted(fetched)
        stats.duration_ms = int((time.perf_counter() - started) * 1000)

        result.transactions = merged
        if first_dataset is None:
            result.provider_state = "ERROR"
            result.provider_message = "No data could be retrieved for the subject wallet."

        log.info(
            "Expansion complete: subject=%s hops=%d/%d fetches=%d/%d txs=%d "
            "(deduped %d) nodes=%d truncated=%s",
            subject,
            stats.reached_hop,
            effective_hops,
            stats.fetches_succeeded,
            stats.fetches_attempted,
            stats.transactions_total,
            stats.transactions_deduplicated,
            stats.nodes_discovered,
            stats.truncation_reasons or "no",
        )
        return result

    # -------------------------------------------------------------- frontier --
    def _select_frontier(
        self,
        candidates: List[str],
        merged: List[Transaction],
        fetched: Set[str],
        subject: str,
        chain: str,
        entity_lookup,
    ) -> List[str]:
        """Choose which counterparties are worth a provider call next.

        Ranking (best first):
          1. unlabelled addresses  — a label is what we are hunting for, so an
             unknown intermediary is the interesting one to expand
          2. higher total USD volume with the subject's known graph
          3. higher transaction count

        Already-labelled addresses are still returned (after the unlabelled ones)
        because a VASP hot wallet can legitimately be a stepping stone, but they
        never displace an unknown address.
        """
        volume: Dict[str, float] = {}
        count: Dict[str, int] = {}
        for tx in merged:
            for address in (tx.from_address, tx.to_address):
                volume[address] = volume.get(address, 0.0) + tx.usd_or_zero
                count[address] = count.get(address, 0) + 1

        unique: List[str] = []
        seen: Set[str] = set()
        for address in candidates:
            if not address or address == subject or address in fetched or address in seen:
                continue
            if volume.get(address, 0.0) < self.min_volume_usd:
                continue
            seen.add(address)
            unique.append(address)

        def labelled(address: str) -> bool:
            if entity_lookup is None:
                return False
            try:
                entity: Optional[Entity] = entity_lookup(address, chain)
            except Exception:  # pragma: no cover - defensive
                return False
            return entity is not None and entity.entity_type != ENTITY_UNKNOWN

        unique.sort(
            key=lambda a: (
                1 if labelled(a) else 0,
                -volume.get(a, 0.0),
                -count.get(a, 0),
                a,
            )
        )
        return unique[: self.max_expand_per_hop]
