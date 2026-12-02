"""Graph and fund-flow models."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from .entity import Entity


@dataclass
class GraphNode:
    """A node in the wallet-transaction graph."""

    node_id: str                       # lowercase address
    chain: str
    node_type: str = "wallet"          # wallet | vasp_deposit_address | vasp | mixer ...
    label: Optional[str] = None        # human readable, e.g. "Binance deposit"
    entity: Optional[Entity] = None
    is_subject: bool = False
    hop: Optional[int] = None          # BFS distance from the subject wallet
    volume_usd: float = 0.0
    tx_count: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.node_id,
            "chain": self.chain,
            "type": self.node_type,
            "label": self.label,
            "entity": self.entity.to_dict() if self.entity else None,
            "is_subject": self.is_subject,
            "hop": self.hop,
            "volume_usd": round(self.volume_usd, 2),
            "tx_count": self.tx_count,
        }


@dataclass
class GraphEdge:
    """An aggregated relationship between two nodes."""

    source: str
    target: str
    edge_type: str = "transfer"
    tx_count: int = 0
    total_amount_usd: float = 0.0
    #: Transfers on this edge that had no USD price. When this equals tx_count,
    #: total_amount_usd is 0.0 because nothing could be priced — not because no
    #: value moved.
    unpriced_tx_count: int = 0
    tokens: List[str] = field(default_factory=list)
    tx_hashes: List[str] = field(default_factory=list)
    first_timestamp: Optional[str] = None
    last_timestamp: Optional[str] = None

    @property
    def edge_id(self) -> str:
        return f"{self.source}->{self.target}"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.edge_id,
            "source": self.source,
            "target": self.target,
            "type": self.edge_type,
            "tx_count": self.tx_count,
            "total_amount_usd": round(self.total_amount_usd, 2),
            "unpriced_tx_count": self.unpriced_tx_count,
            "usd_coverage": (
                round(1.0 - self.unpriced_tx_count / self.tx_count, 3)
                if self.tx_count else 0.0
            ),
            "tokens": list(self.tokens),
            "tx_hashes": self.tx_hashes[:10],
            "first_timestamp": self.first_timestamp,
            "last_timestamp": self.last_timestamp,
        }


@dataclass
class TransactionGraph:
    """Directed multigraph collapsed into aggregated edges."""

    subject: str
    chain: str
    nodes: Dict[str, GraphNode] = field(default_factory=dict)
    edges: Dict[str, GraphEdge] = field(default_factory=dict)

    # ------------------------------------------------------------------ nodes
    def upsert_node(self, node: GraphNode) -> GraphNode:
        existing = self.nodes.get(node.node_id)
        if existing is None:
            self.nodes[node.node_id] = node
            return node
        # Merge: keep the most specific information available.
        if node.entity and not existing.entity:
            existing.entity = node.entity
        if node.label and not existing.label:
            existing.label = node.label
        if node.node_type != "wallet" and existing.node_type == "wallet":
            existing.node_type = node.node_type
        existing.is_subject = existing.is_subject or node.is_subject
        return existing

    def get_node(self, node_id: str) -> Optional[GraphNode]:
        return self.nodes.get(node_id.lower())

    # ------------------------------------------------------------------ edges
    def add_edge_observation(
        self,
        source: str,
        target: str,
        amount_usd: float,
        token: str,
        tx_hash: str,
        timestamp: Optional[str],
        usd_available: bool = True,
    ) -> GraphEdge:
        key = f"{source}->{target}"
        edge = self.edges.get(key)
        if edge is None:
            edge = GraphEdge(source=source, target=target)
            self.edges[key] = edge
        edge.tx_count += 1
        edge.total_amount_usd += amount_usd
        if not usd_available:
            edge.unpriced_tx_count += 1
        if token and token not in edge.tokens:
            edge.tokens.append(token)
        if tx_hash and tx_hash not in edge.tx_hashes:
            edge.tx_hashes.append(tx_hash)
        if timestamp:
            if edge.first_timestamp is None or timestamp < edge.first_timestamp:
                edge.first_timestamp = timestamp
            if edge.last_timestamp is None or timestamp > edge.last_timestamp:
                edge.last_timestamp = timestamp
        return edge

    def outgoing(self, node_id: str) -> List[GraphEdge]:
        return [e for e in self.edges.values() if e.source == node_id]

    def neighbours(self, node_id: str) -> List[str]:
        """Undirected neighbourhood - fund flow can move in either direction."""
        result: List[str] = []
        for edge in self.edges.values():
            if edge.source == node_id and edge.target not in result:
                result.append(edge.target)
            elif edge.target == node_id and edge.source not in result:
                result.append(edge.source)
        return result

    def edge_between(self, a: str, b: str) -> Optional[GraphEdge]:
        return self.edges.get(f"{a}->{b}") or self.edges.get(f"{b}->{a}")

    def to_dict(self) -> Dict[str, Any]:
        return {
            "subject": self.subject,
            "chain": self.chain,
            "node_count": len(self.nodes),
            "edge_count": len(self.edges),
            "nodes": [n.to_dict() for n in self.nodes.values()],
            "edges": [e.to_dict() for e in self.edges.values()],
        }


@dataclass
class FundFlowPath:
    """A traced path from the subject wallet towards a labelled destination."""

    path: List[str]                          # [subject, ..., destination]
    path_labels: List[str] = field(default_factory=list)
    hops: int = 0
    total_amount_usd: float = 0.0            # minimum edge volume along the path
    tx_count: int = 0                        # minimum edge tx count along the path
    tx_hashes: List[str] = field(default_factory=list)
    first_timestamp: Optional[str] = None
    last_timestamp: Optional[str] = None
    destination_entity: Optional[Entity] = None
    association: str = "indirect"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "path": self.path,
            "path_labels": self.path_labels,
            "hops": self.hops,
            "total_amount_usd": round(self.total_amount_usd, 2),
            "tx_count": self.tx_count,
            "tx_hashes": self.tx_hashes[:10],
            "first_timestamp": self.first_timestamp,
            "last_timestamp": self.last_timestamp,
            "association": self.association,
            "destination_entity": (
                self.destination_entity.to_dict() if self.destination_entity else None
            ),
        }
