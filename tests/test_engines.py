"""Tests: MockProvider, graph engine, fund-flow engine, VASP registry."""

from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import context  # noqa: F401

from app.core.constants import (  # noqa: E402
    ENTITY_MIXER,
    ENTITY_UNKNOWN,
    ENTITY_VASP,
    ENTITY_VASP_DEPOSIT,
    STATE_NOT_SUPPORTED,
    STATE_NO_DATA,
    STATE_OK,
)
from app.engines.fund_flow_engine import FundFlowEngine  # noqa: E402
from app.engines.graph_engine import GraphEngine  # noqa: E402
from app.engines.vasp_engine import VaspEngine  # noqa: E402
from app.providers.mock import MockProvider  # noqa: E402
from app.providers.registry import get_data_provider, provider_status_report  # noqa: E402
from app.utils.normalization import normalize_transactions  # noqa: E402

SUBJECT = "0x" + "a" * 40
HOP1 = "0x" + "b" * 40
HOP2 = "0x" + "c" * 40
BINANCE_DEPOSIT = "0xb1de0051000000000000000000000000000000d1"
BINANCE_HOT = "0xb1a0ce55000000000000000000000000000000a1"
MIXER = "0x00deadbeef000000000000000000000000001111"


def tx(from_address, to_address, amount, hours, token="USDT", tx_hash=None):
    return {
        "tx_hash": tx_hash or f"0x{abs(hash((from_address, to_address, hours))):064x}"[:66],
        "from_address": from_address,
        "to_address": to_address,
        "token": token,
        "amount": amount,
        "amount_usd": amount,
        "timestamp": f"2026-06-01T{hours:02d}:00:00Z",
        "block_number": 20_000_000 + hours,
    }


def build_graph(raw_txs, subject=SUBJECT, registry=None):
    transactions = normalize_transactions(raw_txs, "ethereum", "mock", subject=subject)
    vasps = registry or VaspEngine()
    addresses = {subject}
    for t in transactions:
        addresses.add(t.from_address)
        addresses.add(t.to_address)
    entities = asyncio.run(vasps.resolve_entities(addresses, "ethereum", None, subject))
    graph = GraphEngine().build(subject, "ethereum", transactions, entities)
    return graph, transactions, entities


class TestMockProvider(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.provider = MockProvider()

    def test_needs_no_api_key(self):
        self.assertTrue(self.provider.is_configured())
        self.assertFalse(self.provider.requires_api_key)
        self.assertEqual(self.provider.data_origin, "DEMO_SYNTHETIC")

    def test_five_demo_cases_exist(self):
        cases = self.provider.demo_cases()
        self.assertEqual(len(cases), 5)
        ids = [c["case_id"] for c in cases]
        self.assertEqual(ids, ["CASE-001", "CASE-002", "CASE-003", "CASE-004", "CASE-005"])
        for case in cases:
            self.assertEqual(case["data_origin"], "DEMO_SYNTHETIC")

    def test_demo_case_transactions_are_deterministic(self):
        wallet = context.DEMO_WALLETS["CASE-001"]
        first = asyncio.run(self.provider.get_transactions(wallet, "ethereum"))
        second = asyncio.run(self.provider.get_transactions(wallet, "ethereum"))
        self.assertEqual(first.state, STATE_OK)
        self.assertGreater(len(first.data), 20)
        self.assertEqual(first.data, second.data)
        self.assertTrue(first.source.startswith("mock_dataset:"))

    def test_generated_wallet_is_deterministic(self):
        wallet = "0x" + "9" * 40
        a = asyncio.run(self.provider.get_transactions(wallet, "ethereum"))
        b = asyncio.run(self.provider.get_transactions(wallet, "ethereum"))
        self.assertEqual(a.state, b.state)
        self.assertEqual(a.data, b.data)

    def test_unsupported_chain_is_explicit(self):
        result = asyncio.run(self.provider.get_transactions(SUBJECT, "bitcoin"))
        self.assertEqual(result.state, STATE_NOT_SUPPORTED)
        self.assertFalse(result.ok)

    def test_mock_does_not_pretend_to_label_entities(self):
        result = asyncio.run(self.provider.get_entity(BINANCE_HOT, "ethereum"))
        self.assertEqual(result.state, STATE_NOT_SUPPORTED)

    def test_empty_history_case_exists(self):
        """At least one deterministic address must yield NO_DATA."""
        import hashlib

        found = False
        for i in range(400):
            wallet = "0x" + hashlib.sha256(str(i).encode()).hexdigest()[:40]
            result = asyncio.run(self.provider.get_transactions(wallet, "ethereum"))
            if result.state == STATE_NO_DATA:
                found = True
                self.assertEqual(result.data, [])
                break
        self.assertTrue(found, "no synthetic wallet produced an empty history")


class TestProviderRegistry(unittest.TestCase):
    def test_mock_is_active_by_default(self):
        self.assertEqual(get_data_provider().name, "mock")

    def test_status_report_is_honest(self):
        report = {p["provider"]: p for p in provider_status_report()}
        self.assertEqual(report["mock"]["implementation"], "implemented")
        self.assertEqual(report["alchemy"]["implementation"], "implemented")
        self.assertEqual(report["bitquery"]["implementation"], "implemented_not_verified")
        for skeleton in ("trm", "arkham", "elliptic", "chainalysis", "goldrush"):
            self.assertEqual(report[skeleton]["implementation"], "adapter_skeleton")
        # Unconfigured commercial providers must not claim to be configured.
        self.assertFalse(report["trm"]["configured"])

    def test_unconfigured_provider_returns_not_configured(self):
        from app.providers.trm import TrmProvider

        result = asyncio.run(TrmProvider(api_key="").get_entity(SUBJECT, "ethereum"))
        self.assertEqual(result.state, "NOT_CONFIGURED")
        self.assertIn("NOT CONFIGURED", result.message)


class TestVaspRegistry(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.vasps = VaspEngine()

    def test_registry_loaded_and_not_claimed_comprehensive(self):
        summary = self.vasps.registry_summary()
        self.assertGreaterEqual(summary["vasp_count"], 5)
        self.assertFalse(summary["comprehensive"])
        self.assertIn("NOT COMPREHENSIVE", summary["disclaimer"].upper())

    def test_deposit_address_labelled_as_deposit(self):
        entity = self.vasps.lookup(BINANCE_DEPOSIT, "ethereum")
        self.assertIsNotNone(entity)
        self.assertEqual(entity.entity_type, ENTITY_VASP_DEPOSIT)
        self.assertEqual(entity.vasp_id, "binance")
        self.assertIn("deposit_address", entity.tags)

    def test_hot_wallet_labelled_as_vasp(self):
        entity = self.vasps.lookup(BINANCE_HOT, "ethereum")
        self.assertEqual(entity.entity_type, ENTITY_VASP)

    def test_mixer_labelled_as_risk_entity(self):
        entity = self.vasps.lookup(MIXER, "ethereum")
        self.assertIsNotNone(entity)
        self.assertEqual(entity.entity_type, ENTITY_MIXER)

    def test_unknown_address_is_not_labelled(self):
        self.assertIsNone(self.vasps.lookup(SUBJECT, "ethereum"))

    def test_wrong_chain_does_not_match(self):
        self.assertIsNone(self.vasps.lookup(BINANCE_DEPOSIT, "bitcoin"))


class TestGraphEngine(unittest.TestCase):
    def test_nodes_edges_and_aggregation(self):
        graph, _, _ = build_graph([
            tx(SUBJECT, HOP1, 100, 1),
            tx(SUBJECT, HOP1, 150, 2),
            tx(HOP1, BINANCE_DEPOSIT, 200, 3),
        ])
        self.assertEqual(len(graph.nodes), 3)
        self.assertEqual(len(graph.edges), 2)
        edge = graph.edges[f"{SUBJECT}->{HOP1}"]
        self.assertEqual(edge.tx_count, 2)
        self.assertEqual(edge.total_amount_usd, 250)
        self.assertEqual(len(edge.tx_hashes), 2)

    def test_subject_flagged_and_hops_assigned(self):
        graph, _, _ = build_graph([
            tx(SUBJECT, HOP1, 100, 1),
            tx(HOP1, HOP2, 90, 2),
            tx(HOP2, BINANCE_DEPOSIT, 80, 3),
        ])
        self.assertTrue(graph.nodes[SUBJECT].is_subject)
        self.assertEqual(graph.nodes[SUBJECT].hop, 0)
        self.assertEqual(graph.nodes[HOP1].hop, 1)
        self.assertEqual(graph.nodes[HOP2].hop, 2)
        self.assertEqual(graph.nodes[BINANCE_DEPOSIT].hop, 3)

    def test_labelled_nodes_get_entity_and_type(self):
        graph, _, _ = build_graph([tx(SUBJECT, BINANCE_DEPOSIT, 500, 1)])
        node = graph.nodes[BINANCE_DEPOSIT]
        self.assertEqual(node.node_type, "vasp_deposit_address")
        self.assertIsNotNone(node.entity)
        self.assertEqual(node.entity.vasp_id, "binance")
        self.assertEqual(len(GraphEngine.labelled_nodes(graph)), 1)

    def test_unlabelled_node_stays_wallet(self):
        graph, _, _ = build_graph([tx(SUBJECT, HOP1, 10, 1)])
        self.assertEqual(graph.nodes[HOP1].node_type, "wallet")
        self.assertIsNone(graph.nodes[HOP1].entity)

    def test_ui_graph_trims_but_keeps_labelled_nodes(self):
        raw = [tx(SUBJECT, "0x" + f"{i:040x}", 10, i % 24) for i in range(1, 80)]
        raw.append(tx(SUBJECT, BINANCE_DEPOSIT, 900, 5))
        graph, _, _ = build_graph(raw)
        ui = GraphEngine.to_ui_graph(graph, max_nodes=20)
        self.assertTrue(ui["truncated"])
        self.assertEqual(len(ui["nodes"]), 20)
        ids = {n["id"] for n in ui["nodes"]}
        self.assertIn(SUBJECT, ids)
        self.assertIn(BINANCE_DEPOSIT, ids)

    def test_empty_graph_is_safe(self):
        graph, _, _ = build_graph([])
        self.assertEqual(len(graph.nodes), 1)  # subject only
        self.assertEqual(len(graph.edges), 0)


class TestFundFlowEngine(unittest.TestCase):
    def setUp(self):
        self.flows = FundFlowEngine()

    def test_direct_path_is_one_hop_and_direct(self):
        graph, _, _ = build_graph([tx(SUBJECT, BINANCE_DEPOSIT, 500, 1)])
        path = self.flows.shortest_path(graph, BINANCE_DEPOSIT, 3)
        self.assertIsNotNone(path)
        self.assertEqual(path.hops, 1)
        self.assertEqual(path.association, "direct")
        self.assertEqual(path.path, [SUBJECT, BINANCE_DEPOSIT])

    def test_indirect_path_distance(self):
        graph, _, _ = build_graph([
            tx(SUBJECT, HOP1, 100, 1),
            tx(HOP1, HOP2, 90, 2),
            tx(HOP2, BINANCE_DEPOSIT, 80, 3),
        ])
        path = self.flows.shortest_path(graph, BINANCE_DEPOSIT, 3)
        self.assertEqual(path.hops, 3)
        self.assertEqual(path.association, "indirect")

    def test_shortest_path_is_chosen(self):
        graph, _, _ = build_graph([
            tx(SUBJECT, HOP1, 100, 1),
            tx(HOP1, BINANCE_DEPOSIT, 90, 2),
            tx(SUBJECT, BINANCE_DEPOSIT, 400, 3),   # direct shortcut
        ])
        path = self.flows.shortest_path(graph, BINANCE_DEPOSIT, 3)
        self.assertEqual(path.hops, 1)

    def test_hop_limit_is_respected(self):
        graph, _, _ = build_graph([
            tx(SUBJECT, HOP1, 100, 1),
            tx(HOP1, HOP2, 90, 2),
            tx(HOP2, BINANCE_DEPOSIT, 80, 3),
        ])
        self.assertIsNone(self.flows.shortest_path(graph, BINANCE_DEPOSIT, 2))
        self.assertIsNotNone(self.flows.shortest_path(graph, BINANCE_DEPOSIT, 3))

    def test_path_metrics_use_weakest_leg(self):
        graph, _, _ = build_graph([
            tx(SUBJECT, HOP1, 100, 1),
            tx(SUBJECT, HOP1, 100, 2),
            tx(HOP1, BINANCE_DEPOSIT, 50, 3),
        ])
        path = self.flows.shortest_path(graph, BINANCE_DEPOSIT, 3)
        # min over legs: volume 50 (leg 2), tx_count 1 (leg 2)
        self.assertEqual(path.total_amount_usd, 50)
        self.assertEqual(path.tx_count, 1)

    def test_incoming_only_relationship_flagged_bidirectional(self):
        """A VASP paying the wallet is not the same as the wallet depositing."""
        graph, _, _ = build_graph([tx(BINANCE_DEPOSIT, SUBJECT, 500, 1)])
        path = self.flows.shortest_path(graph, BINANCE_DEPOSIT, 3)
        self.assertIsNotNone(path)
        self.assertTrue(path.association.endswith("_bidirectional"))

    def test_trace_to_labelled_returns_one_path_per_destination(self):
        graph, _, _ = build_graph([
            tx(SUBJECT, BINANCE_DEPOSIT, 500, 1),
            tx(SUBJECT, HOP1, 100, 2),
            tx(HOP1, "0xc0de0051000000000000000000000000000000d1", 90, 3),
        ])
        paths = self.flows.trace_to_labelled(graph, 3)
        self.assertEqual(len(paths), 2)
        self.assertEqual(paths[0].hops, 1)          # sorted by distance
        grouped = self.flows.aggregate_by_vasp(paths)
        self.assertEqual(set(grouped), {"binance", "coinbase"})

    def test_no_labelled_destination_returns_empty(self):
        graph, _, _ = build_graph([tx(SUBJECT, HOP1, 100, 1), tx(HOP1, HOP2, 90, 2)])
        self.assertEqual(self.flows.trace_to_labelled(graph, 3), [])

    def test_direct_and_indirect_split(self):
        graph, _, _ = build_graph([
            tx(SUBJECT, BINANCE_DEPOSIT, 500, 1),
            tx(SUBJECT, HOP1, 100, 2),
            tx(HOP1, "0xa4a0e00000000000000000000000000000000ba1", 90, 3),
        ])
        paths = self.flows.trace_to_labelled(graph, 3)
        direct, indirect = FundFlowEngine.direct_and_indirect(paths)
        self.assertEqual(len(direct), 1)
        self.assertEqual(len(indirect), 1)

    def test_classify_association(self):
        self.assertEqual(FundFlowEngine.classify_association(1), "direct")
        self.assertEqual(FundFlowEngine.classify_association(3), "indirect")


if __name__ == "__main__":
    unittest.main(verbosity=2)
