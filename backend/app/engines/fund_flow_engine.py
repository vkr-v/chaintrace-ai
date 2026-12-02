"""Fund-Flow Engine.

Traces value movement from the suspect wallet towards labelled destinations
(VASP-associated addresses and risk entities) and computes the metrics the
attribution engine needs:

    path, path distance (hops), relevant volume, relevant tx count, timestamps,
    direct vs indirect association.

Direction matters: fund flow follows OUTGOING edges (wallet -> ... -> VASP).
If no outgoing path exists, an undirected path is reported and explicitly
flagged as ``bidirectional`` so the investigator is not misled.
"""

from __future__ import annotations

from collections import deque
from typing import Dict, List, Optional, Tuple

from ..core.constants import ASSOCIATION_DIRECT, ASSOCIATION_INDIRECT, ENTITY_UNKNOWN
from ..core.logging_config import get_logger
from ..models.graph import FundFlowPath, GraphEdge, TransactionGraph

log = get_logger("engines.fund_flow")


class FundFlowEngine:
    """Breadth-first fund-flow tracing over the aggregated graph."""

    def trace_to_labelled(
        self, graph: TransactionGraph, max_hops: int = 3
    ) -> List[FundFlowPath]:
        """Return one shortest path per labelled destination address."""
        targets = [
            node.node_id
            for node in graph.nodes.values()
            if node.entity is not None
            and node.entity.entity_type != ENTITY_UNKNOWN
            and not node.is_subject
        ]
        paths: List[FundFlowPath] = []
        for target in targets:
            path = self.shortest_path(graph, target, max_hops)
            if path is not None:
                paths.append(path)
        paths.sort(key=lambda p: (p.hops, -p.total_amount_usd))
        return paths

    # ------------------------------------------------------------ path search -
    def shortest_path(
        self, graph: TransactionGraph, target: str, max_hops: int = 3
    ) -> Optional[FundFlowPath]:
        target = target.lower()
        route = self._bfs(graph, target, max_hops, directed=True)
        directed = True
        if route is None:
            route = self._bfs(graph, target, max_hops, directed=False)
            directed = False
        if route is None:
            return None
        return self._build_path(graph, route, directed)

    def _bfs(
        self,
        graph: TransactionGraph,
        target: str,
        max_hops: int,
        directed: bool,
    ) -> Optional[List[str]]:
        start = graph.subject
        if start == target:
            return [start]
        if start not in graph.nodes or target not in graph.nodes:
            return None
        visited = {start}
        queue: deque = deque([(start, [start])])
        while queue:
            current, route = queue.popleft()
            if len(route) - 1 >= max_hops:
                continue
            neighbours = (
                [e.target for e in graph.outgoing(current)]
                if directed
                else graph.neighbours(current)
            )
            for neighbour in neighbours:
                if neighbour in visited:
                    continue
                new_route = route + [neighbour]
                if neighbour == target:
                    return new_route
                visited.add(neighbour)
                queue.append((neighbour, new_route))
        return None

    # -------------------------------------------------------------- metrics --
    def _build_path(
        self, graph: TransactionGraph, route: List[str], directed: bool
    ) -> FundFlowPath:
        hops = max(0, len(route) - 1)
        edges: List[GraphEdge] = []
        for index in range(len(route) - 1):
            edge = graph.edges.get(f"{route[index]}->{route[index + 1]}")
            if edge is None:
                edge = graph.edge_between(route[index], route[index + 1])
            if edge is not None:
                edges.append(edge)

        # A chain is only as strong as its weakest leg -> use the minimum.
        volume = min((e.total_amount_usd for e in edges), default=0.0)
        tx_count = min((e.tx_count for e in edges), default=0)
        tx_hashes: List[str] = []
        for edge in edges:
            for tx_hash in edge.tx_hashes[:5]:
                if tx_hash and tx_hash not in tx_hashes:
                    tx_hashes.append(tx_hash)

        timestamps = [e.first_timestamp for e in edges if e.first_timestamp]
        last_timestamps = [e.last_timestamp for e in edges if e.last_timestamp]

        destination_node = graph.nodes.get(route[-1])
        labels: List[str] = []
        for node_id in route:
            node = graph.nodes.get(node_id)
            labels.append((node.label if node and node.label else None) or node_id)

        path = FundFlowPath(
            path=route,
            path_labels=labels,
            hops=hops,
            total_amount_usd=volume,
            tx_count=tx_count,
            tx_hashes=tx_hashes,
            first_timestamp=min(timestamps) if timestamps else None,
            last_timestamp=max(last_timestamps) if last_timestamps else None,
            destination_entity=destination_node.entity if destination_node else None,
            association=ASSOCIATION_DIRECT if hops <= 1 else ASSOCIATION_INDIRECT,
        )
        if not directed:
            path.association = f"{path.association}_bidirectional"
        return path

    # ------------------------------------------------------------- utilities -
    @staticmethod
    def classify_association(hops: int) -> str:
        return ASSOCIATION_DIRECT if hops <= 1 else ASSOCIATION_INDIRECT

    @staticmethod
    def aggregate_by_vasp(paths: List[FundFlowPath]) -> Dict[str, List[FundFlowPath]]:
        """Group traced paths by the VASP id of their destination entity."""
        grouped: Dict[str, List[FundFlowPath]] = {}
        for path in paths:
            entity = path.destination_entity
            if entity is None or not entity.vasp_id:
                continue
            grouped.setdefault(entity.vasp_id, []).append(path)
        return grouped

    @staticmethod
    def direct_and_indirect(
        paths: List[FundFlowPath],
    ) -> Tuple[List[FundFlowPath], List[FundFlowPath]]:
        direct = [p for p in paths if p.hops <= 1]
        indirect = [p for p in paths if p.hops > 1]
        return direct, indirect
