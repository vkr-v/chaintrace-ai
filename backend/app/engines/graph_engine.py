"""Graph Engine.

Builds the wallet-transaction graph from normalized transactions and annotates
each node with entity labels from the VASP registry / intelligence provider.

Nodes: wallets, VASP-associated addresses, risk entities.
Edges: aggregated transfer relationships (with tx hashes preserved as evidence).
"""

from __future__ import annotations

from collections import deque
from typing import Dict, List, Optional

from ..core.constants import ENTITY_UNKNOWN, ENTITY_VASP, ENTITY_VASP_DEPOSIT
from ..core.logging_config import get_logger
from ..models.entity import Entity
from ..models.graph import GraphNode, TransactionGraph
from ..models.transaction import Transaction

log = get_logger("engines.graph")

NODE_TYPE_BY_ENTITY = {
    ENTITY_VASP: "vasp",
    ENTITY_VASP_DEPOSIT: "vasp_deposit_address",
}


class GraphEngine:
    """Constructs and annotates the transaction graph."""

    def build(
        self,
        subject: str,
        chain: str,
        transactions: List[Transaction],
        entities: Optional[Dict[str, Entity]] = None,
    ) -> TransactionGraph:
        subject = subject.lower()
        entities = entities or {}
        graph = TransactionGraph(subject=subject, chain=chain)

        graph.upsert_node(
            GraphNode(
                node_id=subject,
                chain=chain,
                node_type="subject_wallet",
                label="Suspect wallet",
                is_subject=True,
                hop=0,
            )
        )

        for tx in transactions:
            for address in (tx.from_address, tx.to_address):
                self._ensure_node(graph, address, chain, entities)
            graph.add_edge_observation(
                source=tx.from_address,
                target=tx.to_address,
                amount_usd=tx.usd_or_zero,
                usd_available=tx.usd_available,
                token=tx.token,
                tx_hash=tx.tx_hash,
                timestamp=tx.timestamp,
            )

        self._accumulate_node_totals(graph, transactions)
        self.assign_hops(graph)
        log.info(
            "Graph built: %d nodes, %d edges (subject=%s)",
            len(graph.nodes),
            len(graph.edges),
            subject,
        )
        return graph

    # ------------------------------------------------------------- internals -
    def _ensure_node(
        self,
        graph: TransactionGraph,
        address: str,
        chain: str,
        entities: Dict[str, Entity],
    ) -> GraphNode:
        address = address.lower()
        entity = entities.get(address)
        node_type = "wallet"
        label = None
        if entity and entity.entity_type != ENTITY_UNKNOWN:
            node_type = NODE_TYPE_BY_ENTITY.get(entity.entity_type, entity.entity_type)
            label = entity.name or entity.entity_type
        node = GraphNode(
            node_id=address,
            chain=chain,
            node_type=node_type,
            label=label,
            entity=entity,
            is_subject=address == graph.subject,
        )
        return graph.upsert_node(node)

    @staticmethod
    def _accumulate_node_totals(
        graph: TransactionGraph, transactions: List[Transaction]
    ) -> None:
        for tx in transactions:
            for address in (tx.from_address, tx.to_address):
                node = graph.nodes.get(address)
                if node is None:
                    continue
                node.tx_count += 1
                node.volume_usd += tx.usd_or_zero

    @staticmethod
    def assign_hops(graph: TransactionGraph) -> None:
        """BFS from the subject wallet over the undirected graph."""
        start = graph.subject
        if start not in graph.nodes:
            return
        for node in graph.nodes.values():
            node.hop = None
        graph.nodes[start].hop = 0
        queue = deque([start])
        while queue:
            current = queue.popleft()
            current_hop = graph.nodes[current].hop or 0
            for neighbour in graph.neighbours(current):
                node = graph.nodes.get(neighbour)
                if node is None or node.hop is not None:
                    continue
                node.hop = current_hop + 1
                queue.append(neighbour)

    @staticmethod
    def labelled_nodes(graph: TransactionGraph) -> List[GraphNode]:
        return [
            node
            for node in graph.nodes.values()
            if node.entity is not None and node.entity.entity_type != ENTITY_UNKNOWN
        ]

    @staticmethod
    def to_ui_graph(graph: TransactionGraph, max_nodes: int = 60) -> Dict[str, object]:
        """Trim the graph for the frontend, always keeping labelled nodes."""
        nodes = list(graph.nodes.values())
        if len(nodes) <= max_nodes:
            return graph.to_dict()

        def priority(node: GraphNode) -> tuple:
            labelled = node.entity is not None and node.entity.entity_type != ENTITY_UNKNOWN
            return (
                0 if node.is_subject else (1 if labelled else 2),
                node.hop if node.hop is not None else 99,
                -node.volume_usd,
            )

        kept = sorted(nodes, key=priority)[:max_nodes]
        kept_ids = {n.node_id for n in kept}
        return {
            "subject": graph.subject,
            "chain": graph.chain,
            "node_count": len(kept),
            "edge_count": sum(
                1
                for e in graph.edges.values()
                if e.source in kept_ids and e.target in kept_ids
            ),
            "truncated": True,
            "nodes": [n.to_dict() for n in kept],
            "edges": [
                e.to_dict()
                for e in graph.edges.values()
                if e.source in kept_ids and e.target in kept_ids
            ],
        }
