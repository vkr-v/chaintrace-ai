"""Phase 1 tests: bounded recursive multi-hop expansion.

These use a fake fetcher, so they exercise the real ExpansionEngine with no
network and no provider keys. Each address is given a scripted transaction list,
which lets us construct cycles, duplicates, paginated responses and failures
deterministically.
"""

from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import context  # noqa: F401

from app.core.constants import (  # noqa: E402
    DATA_LIVE,
    RETRIEVAL_CACHE,
    RETRIEVAL_PROVIDER,
    TRUNCATED_EDGE_LIMIT,
    TRUNCATED_FETCH_LIMIT,
    TRUNCATED_NODE_LIMIT,
)
from app.engines.expansion_engine import (  # noqa: E402
    ExpansionEngine,
    transaction_identity,
)
from app.models.transaction import Transaction  # noqa: E402

S = "0x" + "a0" * 20          # subject
A = "0x" + "a1" * 20          # hop 1
B = "0x" + "b2" * 20          # hop 2
C = "0x" + "c3" * 20          # hop 3
VASP = "0xb1de0051000000000000000000000000000000d1"


def tx(from_address, to_address, amount=1000.0, hours=1, token="USDT", tx_hash=None):
    return Transaction(
        tx_hash=tx_hash or f"0x{abs(hash((from_address, to_address, hours, amount))):064x}"[:66],
        chain="ethereum",
        from_address=from_address.lower(),
        to_address=to_address.lower(),
        token=token,
        amount=amount,
        amount_usd=amount,
        timestamp=f"2026-06-01T{hours:02d}:00:00Z",
        block_number=20_000_000 + hours,
        provider="fake",
        data_origin=DATA_LIVE,
    )


class FakeDataset:
    """Minimal stand-in for WalletDataset."""

    def __init__(self, transactions, *, provider="fake", state="OK", cache_hit=False,
                 warnings=None, source="fake_api", data_origin=DATA_LIVE, message=""):
        self.transactions = list(transactions)
        self.provider = provider
        self.source = source
        self.data_origin = data_origin
        self.provider_state = state
        self.provider_message = message
        self.cache_hit = cache_hit
        self.warnings = list(warnings or [])
        self.fell_back_to_mock = False
        self.provider_meta = {}
        self.summary = None

    @property
    def is_empty(self):
        return not self.transactions


class FakeProvider:
    """Scripted fetcher. Records every address fetched, in order."""

    def __init__(self, script, *, fail_for=None, raise_for=None, pages=None):
        self.script = {k.lower(): v for k, v in script.items()}
        self.fail_for = {a.lower() for a in (fail_for or [])}
        self.raise_for = {a.lower() for a in (raise_for or [])}
        self.pages = {k.lower(): list(v) for k, v in (pages or {}).items()}
        self.calls = []

    async def __call__(self, address, chain, use_cache):
        address = address.lower()
        self.calls.append(address)
        if address in self.raise_for:
            raise RuntimeError("simulated provider crash")
        if address in self.fail_for:
            return FakeDataset([], state="ERROR", message="simulated provider error")
        if address in self.pages:
            # Provider pagination: the adapter is expected to have already
            # concatenated its pages, so we hand back the flattened result.
            flattened = [t for page in self.pages[address] for t in page]
            return FakeDataset(flattened)
        return FakeDataset(self.script.get(address, []))


def run(coro):
    return asyncio.run(coro)


class TestSingleHop(unittest.TestCase):
    def test_one_hop_fetches_subject_only(self):
        provider = FakeProvider({S: [tx(S, A), tx(S, VASP)]})
        engine = ExpansionEngine()
        result = run(engine.expand(S, "ethereum", 1, provider))

        self.assertEqual(provider.calls, [S])
        self.assertEqual(len(result.transactions), 2)
        self.assertEqual(result.stats.reached_hop, 0)
        self.assertEqual(result.stats.fetches_succeeded, 1)

    def test_provenance_is_stamped(self):
        provider = FakeProvider({S: [tx(S, A)]})
        result = run(ExpansionEngine().expand(S, "ethereum", 1, provider))
        record = result.transactions[0]
        self.assertEqual(record.retrieval, RETRIEVAL_PROVIDER)
        self.assertEqual(record.fetched_for, S.lower())
        self.assertEqual(record.fetch_hop, 0)
        self.assertEqual(record.source, "fake_api")
        self.assertEqual(record.data_origin, DATA_LIVE)
        self.assertIn("fetch_hop", record.to_dict())

    def test_cache_retrieval_is_labelled_separately_from_origin(self):
        class CachedProvider(FakeProvider):
            async def __call__(self, address, chain, use_cache):
                self.calls.append(address.lower())
                return FakeDataset([tx(S, A)], cache_hit=True)

        result = run(ExpansionEngine().expand(S, "ethereum", 1, CachedProvider({})))
        self.assertEqual(result.transactions[0].retrieval, RETRIEVAL_CACHE)
        # A cached live record is still live data.
        self.assertEqual(result.transactions[0].data_origin, DATA_LIVE)
        self.assertEqual(result.stats.fetches_from_cache, 1)

    def test_direction_is_relative_to_subject_not_fetched_address(self):
        provider = FakeProvider({S: [tx(S, A)], A: [tx(A, B)]})
        result = run(ExpansionEngine().expand(S, "ethereum", 2, provider))
        by_edge = {(t.from_address, t.to_address): t for t in result.transactions}
        self.assertEqual(by_edge[(S.lower(), A.lower())].direction, "out")
        # A -> B involves neither side of the subject wallet.
        self.assertIsNone(by_edge[(A.lower(), B.lower())].direction)


class TestMultiHop(unittest.TestCase):
    def test_two_hop_discovers_second_level(self):
        provider = FakeProvider({S: [tx(S, A)], A: [tx(A, VASP)]})
        result = run(ExpansionEngine().expand(S, "ethereum", 2, provider))

        self.assertIn(A.lower(), provider.calls)
        self.assertEqual(len(result.transactions), 2)
        edges = {(t.from_address, t.to_address) for t in result.transactions}
        self.assertIn((A.lower(), VASP.lower()), edges)
        self.assertEqual(result.stats.reached_hop, 1)

    def test_three_hop_reaches_vasp_only_via_recursion(self):
        """The whole point of Phase 1: this path is invisible from one fetch."""
        provider = FakeProvider({
            S: [tx(S, A, 5000)],
            A: [tx(A, B, 4800)],
            B: [tx(B, VASP, 4600)],
        })
        result = run(ExpansionEngine().expand(S, "ethereum", 3, provider))

        edges = {(t.from_address, t.to_address) for t in result.transactions}
        self.assertEqual(edges, {
            (S.lower(), A.lower()),
            (A.lower(), B.lower()),
            (B.lower(), VASP.lower()),
        })
        self.assertEqual(result.stats.reached_hop, 2)
        self.assertEqual(result.stats.fetches_succeeded, 3)

    def test_hop_limit_stops_expansion(self):
        provider = FakeProvider({
            S: [tx(S, A)], A: [tx(A, B)], B: [tx(B, C)], C: [tx(C, VASP)],
        })
        result = run(ExpansionEngine().expand(S, "ethereum", 2, provider))
        self.assertNotIn(B.lower(), provider.calls)
        edges = {(t.from_address, t.to_address) for t in result.transactions}
        self.assertNotIn((B.lower(), C.lower()), edges)

    def test_expansion_can_be_disabled(self):
        provider = FakeProvider({S: [tx(S, A)], A: [tx(A, VASP)]})
        result = run(ExpansionEngine().expand(S, "ethereum", 3, provider, enabled=False))
        self.assertEqual(provider.calls, [S])
        self.assertIn("EXPANSION_DISABLED", result.stats.truncation_reasons)

    def test_per_hop_audit_recorded(self):
        provider = FakeProvider({S: [tx(S, A)], A: [tx(A, VASP)]})
        result = run(ExpansionEngine().expand(S, "ethereum", 2, provider))
        self.assertEqual(len(result.stats.per_hop), 2)
        self.assertEqual(result.stats.per_hop[0]["hop"], 0)
        self.assertGreaterEqual(result.stats.per_hop[1]["fetched"], 1)


class TestCycleProtection(unittest.TestCase):
    def test_direct_cycle_terminates(self):
        provider = FakeProvider({
            S: [tx(S, A)],
            A: [tx(A, S), tx(A, B)],
            B: [tx(B, A), tx(B, S)],
        })
        result = run(ExpansionEngine().expand(S, "ethereum", 3, provider))
        # Each address fetched at most once, despite the mutual references.
        self.assertEqual(len(provider.calls), len(set(provider.calls)))
        self.assertNotIn(S.lower(), provider.calls[1:])
        self.assertTrue(result.transactions)

    def test_self_loop_does_not_hang(self):
        provider = FakeProvider({S: [tx(S, S)], })
        result = run(ExpansionEngine().expand(S, "ethereum", 3, provider))
        self.assertEqual(provider.calls, [S])
        self.assertEqual(len(result.transactions), 1)

    def test_long_ring_is_bounded(self):
        ring = [S, A, B, C]
        script = {ring[i]: [tx(ring[i], ring[(i + 1) % 4])] for i in range(4)}
        provider = FakeProvider(script)
        result = run(ExpansionEngine().expand(S, "ethereum", 3, provider))
        self.assertEqual(len(provider.calls), len(set(provider.calls)))
        self.assertLessEqual(len(provider.calls), 4)
        self.assertTrue(result.stats.transactions_total > 0)


class TestDeduplication(unittest.TestCase):
    def test_same_transfer_seen_from_both_sides_is_kept_once(self):
        shared = tx(S, A, 2500, hours=5, tx_hash="0x" + "d1" * 32)
        provider = FakeProvider({
            S: [shared],
            A: [tx(shared.from_address, shared.to_address, shared.amount,
                   hours=5, tx_hash=shared.tx_hash)],
        })
        result = run(ExpansionEngine().expand(S, "ethereum", 2, provider))
        self.assertEqual(len(result.transactions), 1)
        self.assertEqual(result.stats.transactions_deduplicated, 1)

    def test_same_hash_different_legs_both_kept(self):
        """One tx hash can carry several distinct transfers; do not collapse them."""
        h = "0x" + "e2" * 32
        provider = FakeProvider({
            S: [tx(S, A, 100, hours=3, token="USDT", tx_hash=h),
                tx(S, B, 250, hours=3, token="DAI", tx_hash=h)],
        })
        result = run(ExpansionEngine().expand(S, "ethereum", 1, provider))
        self.assertEqual(len(result.transactions), 2)
        self.assertEqual(result.stats.transactions_deduplicated, 0)

    def test_identity_key_is_stable(self):
        a = tx(S, A, 100, hours=2, tx_hash="0x" + "f3" * 32)
        b = tx(S, A, 100, hours=2, tx_hash="0x" + "f3" * 32)
        self.assertEqual(transaction_identity(a), transaction_identity(b))


class TestPagination(unittest.TestCase):
    def test_multi_page_response_is_merged_and_deduplicated(self):
        page1 = [tx(S, A, 100, hours=1), tx(S, B, 200, hours=2)]
        page2 = [tx(S, C, 300, hours=3), page1[0]]      # overlapping page boundary
        provider = FakeProvider({}, pages={S: [page1, page2]})
        result = run(ExpansionEngine().expand(S, "ethereum", 1, provider))
        self.assertEqual(len(result.transactions), 3)
        self.assertEqual(result.stats.transactions_deduplicated, 1)

    def test_large_page_respects_per_node_cap(self):
        many = [tx(S, f"0x{i:040x}", amount=float(i + 1), hours=i % 24) for i in range(60)]
        provider = FakeProvider({S: many})
        engine = ExpansionEngine(max_tx_per_node=10)
        result = run(engine.expand(S, "ethereum", 1, provider))
        self.assertEqual(len(result.transactions), 10)
        self.assertIn("TX_PER_NODE_LIMIT", result.stats.truncation_reasons)
        # The cap keeps the highest-value transfers, not an arbitrary slice.
        self.assertGreaterEqual(min(t.amount_usd for t in result.transactions), 51.0)


class TestLimits(unittest.TestCase):
    def test_node_limit_truncates_and_reports(self):
        many = [tx(S, f"0x{i:040x}", amount=100.0, hours=i % 24) for i in range(40)]
        provider = FakeProvider({S: many})
        engine = ExpansionEngine(max_nodes=6)
        result = run(engine.expand(S, "ethereum", 1, provider))
        nodes = {t.from_address for t in result.transactions} | {
            t.to_address for t in result.transactions
        }
        self.assertLessEqual(len(nodes), 6)
        self.assertTrue(result.stats.truncated)
        self.assertIn(TRUNCATED_NODE_LIMIT, result.stats.truncation_reasons)

    def test_edge_limit_truncates_and_reports(self):
        many = [tx(S, f"0x{i:040x}", amount=100.0, hours=i % 24) for i in range(20)]
        provider = FakeProvider({S: many})
        engine = ExpansionEngine(max_edges=5, max_nodes=500)
        result = run(engine.expand(S, "ethereum", 1, provider))
        edges = {(t.from_address, t.to_address) for t in result.transactions}
        self.assertLessEqual(len(edges), 5)
        self.assertIn(TRUNCATED_EDGE_LIMIT, result.stats.truncation_reasons)

    def test_fetch_budget_caps_provider_calls(self):
        script = {S: [tx(S, f"0x{i:040x}", amount=1000.0 - i) for i in range(10)]}
        for i in range(10):
            script[f"0x{i:040x}"] = [tx(f"0x{i:040x}", VASP, 500)]
        provider = FakeProvider(script)
        engine = ExpansionEngine(max_fetches=3)
        result = run(engine.expand(S, "ethereum", 3, provider))
        self.assertLessEqual(len(provider.calls), 3)
        self.assertIn(TRUNCATED_FETCH_LIMIT, result.stats.truncation_reasons)

    def test_expand_per_hop_cap(self):
        script = {S: [tx(S, f"0x{i:040x}", amount=1000.0 - i) for i in range(10)]}
        for i in range(10):
            script[f"0x{i:040x}"] = [tx(f"0x{i:040x}", VASP, 500)]
        provider = FakeProvider(script)
        engine = ExpansionEngine(max_expand_per_hop=2, max_fetches=50)
        run(engine.expand(S, "ethereum", 2, provider))
        self.assertEqual(len(provider.calls), 3)      # subject + 2 counterparties

    def test_time_budget_stops_expansion(self):
        script = {S: [tx(S, f"0x{i:040x}", amount=1000.0 - i) for i in range(6)]}
        for i in range(6):
            script[f"0x{i:040x}"] = [tx(f"0x{i:040x}", VASP, 100)]
        provider = FakeProvider(script)
        engine = ExpansionEngine(budget_seconds=0.0)
        result = run(engine.expand(S, "ethereum", 3, provider))
        # Hop 0 still runs; deeper hops are abandoned within budget.
        self.assertGreaterEqual(len(provider.calls), 1)
        self.assertTrue(result.stats.truncated)

    def test_limits_are_reported(self):
        result = run(ExpansionEngine(max_nodes=11).expand(
            S, "ethereum", 1, FakeProvider({S: [tx(S, A)]})
        ))
        self.assertEqual(result.stats.limits["max_nodes"], 11)
        self.assertIn("max_edges", result.stats.to_dict()["limits"])


class TestFailureHandling(unittest.TestCase):
    def test_hop1_failure_does_not_lose_hop0_data(self):
        provider = FakeProvider({S: [tx(S, A), tx(S, B)]}, fail_for=[A, B])
        result = run(ExpansionEngine().expand(S, "ethereum", 2, provider))
        self.assertEqual(len(result.transactions), 2)
        self.assertEqual(result.stats.fetches_succeeded, 1)
        self.assertTrue(any("incomplete" in w for w in result.stats.warnings))

    def test_provider_exception_is_contained(self):
        provider = FakeProvider({S: [tx(S, A)]}, raise_for=[A])
        result = run(ExpansionEngine().expand(S, "ethereum", 2, provider))
        self.assertEqual(len(result.transactions), 1)
        self.assertEqual(result.stats.fetches_failed, 1)
        self.assertTrue(any("Fetch failed" in w for w in result.stats.warnings))

    def test_subject_failure_reports_error_state(self):
        provider = FakeProvider({}, fail_for=[S])
        result = run(ExpansionEngine().expand(S, "ethereum", 2, provider))
        self.assertTrue(result.is_empty)
        self.assertEqual(result.provider_state, "ERROR")

    def test_partial_response_keeps_successful_branch(self):
        """One branch fails, the other still reaches the VASP."""
        provider = FakeProvider(
            {S: [tx(S, A, 900), tx(S, B, 800)], B: [tx(B, VASP, 700)]},
            fail_for=[A],
        )
        result = run(ExpansionEngine().expand(S, "ethereum", 2, provider))
        edges = {(t.from_address, t.to_address) for t in result.transactions}
        self.assertIn((B.lower(), VASP.lower()), edges)
        self.assertEqual(result.stats.fetches_failed, 0)   # ERROR state, not a raise
        self.assertTrue(result.stats.warnings)

    def test_empty_hop_response_is_not_an_error(self):
        provider = FakeProvider({S: [tx(S, A)], A: []})
        result = run(ExpansionEngine().expand(S, "ethereum", 2, provider))
        self.assertEqual(len(result.transactions), 1)
        self.assertEqual(result.stats.fetches_failed, 0)

    def test_stats_serialise_cleanly(self):
        provider = FakeProvider({S: [tx(S, A)], A: [tx(A, VASP)]})
        result = run(ExpansionEngine().expand(S, "ethereum", 2, provider))
        data = result.stats.to_dict()
        for key in ("enabled", "requested_max_hops", "reached_hop", "fetches",
                    "transactions", "nodes_discovered", "truncated",
                    "truncation_reasons", "per_hop", "limits", "duration_ms"):
            self.assertIn(key, data)


class TestRelevanceOrdering(unittest.TestCase):
    def test_unlabelled_addresses_are_expanded_first(self):
        """A known VASP tells us nothing new; an unknown intermediary might."""
        script = {
            S: [tx(S, VASP, 9_000_000), tx(S, A, 10)],
            A: [tx(A, B, 5)],
            VASP: [tx(VASP, C, 1)],
        }
        provider = FakeProvider(script)

        def lookup(address, chain):
            if address.lower() == VASP.lower():
                from app.models.entity import Entity
                return Entity(address=address, chain=chain, entity_type="vasp",
                              name="Binance", vasp_id="binance", confidence=0.9)
            return None

        engine = ExpansionEngine(max_expand_per_hop=1, max_fetches=10)
        run(engine.expand(S, "ethereum", 2, provider, entity_lookup=lookup))
        # Despite VASP having vastly higher volume, the unknown A is expanded.
        self.assertIn(A.lower(), provider.calls)
        self.assertNotIn(VASP.lower(), provider.calls)

    def test_higher_volume_unlabelled_wins(self):
        script = {
            S: [tx(S, A, 50), tx(S, B, 5000)],
            A: [tx(A, VASP, 10)],
            B: [tx(B, VASP, 4000)],
        }
        provider = FakeProvider(script)
        engine = ExpansionEngine(max_expand_per_hop=1, max_fetches=10)
        run(engine.expand(S, "ethereum", 2, provider))
        self.assertIn(B.lower(), provider.calls)
        self.assertNotIn(A.lower(), provider.calls)


if __name__ == "__main__":
    unittest.main(verbosity=2)
