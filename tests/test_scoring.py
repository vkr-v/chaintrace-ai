"""Tests: attribution scoring, ranking, risk scoring and evidence generation."""

from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import context  # noqa: F401

from app.core.config import settings  # noqa: E402
from app.engines.fund_flow_engine import FundFlowEngine  # noqa: E402
from app.engines.graph_engine import GraphEngine  # noqa: E402
from app.engines.risk_engine import RiskEngine  # noqa: E402
from app.engines.scoring_engine import ScoringEngine  # noqa: E402
from app.engines.vasp_engine import VaspEngine  # noqa: E402
from app.models.entity import Entity  # noqa: E402
from app.models.graph import FundFlowPath  # noqa: E402
from app.services.evidence_service import EvidenceService  # noqa: E402
from app.utils.normalization import normalize_transactions  # noqa: E402

SUBJECT = "0x" + "a" * 40
HOP1 = "0x" + "b" * 40
HOP2 = "0x" + "c" * 40
BINANCE_DEPOSIT = "0xb1de0051000000000000000000000000000000d1"
COINBASE_DEPOSIT = "0xc0de0051000000000000000000000000000000d1"
MIXER = "0x00deadbeef000000000000000000000000001111"
SANCTIONED = "0x5a4c1104ed0000000000000000000000000005a1"
P2P = "0x0d1e5c0000000000000000000000000000000901"

_VASPS = VaspEngine()


def tx(from_address, to_address, amount, hours=1, minutes=0, token="USDT"):
    return {
        "tx_hash": f"0x{abs(hash((from_address, to_address, hours, minutes, amount))):064x}"[:66],
        "from_address": from_address,
        "to_address": to_address,
        "token": token,
        "amount": amount,
        "amount_usd": amount,
        "timestamp": f"2026-06-01T{hours:02d}:{minutes:02d}:00Z",
        "block_number": 20_000_000 + hours * 60 + minutes,
    }


def pipeline(raw_txs, subject=SUBJECT, max_hops=3):
    """Run normalize -> entities -> graph -> flows and return the pieces."""
    transactions = normalize_transactions(raw_txs, "ethereum", "mock", subject=subject)
    addresses = {subject}
    for t in transactions:
        addresses.add(t.from_address)
        addresses.add(t.to_address)
    entities = asyncio.run(_VASPS.resolve_entities(addresses, "ethereum", None, subject))
    graph = GraphEngine().build(subject, "ethereum", transactions, entities)
    flows = FundFlowEngine().trace_to_labelled(graph, max_hops)
    return transactions, entities, graph, flows


def candidates_from(flows, max_hops=3, engine=None):
    engine = engine or ScoringEngine()
    grouped = FundFlowEngine().aggregate_by_vasp(flows)
    result = []
    for vasp_id, paths in grouped.items():
        vasp = _VASPS.get_vasp(vasp_id)
        result.append(
            engine.score_candidate(
                vasp_id, vasp.name if vasp else vasp_id,
                vasp.category if vasp else "unknown", paths, max_hops,
            )
        )
    return result


def fake_path(hops, volume, tx_count, confidence=0.85, deposit=True):
    entity = Entity(
        address=BINANCE_DEPOSIT, chain="ethereum",
        entity_type="vasp_deposit_address", name="Binance deposit address",
        vasp_id="binance", confidence=confidence,
        tags=["deposit_address"] if deposit else ["hot_wallet"],
    )
    path = [SUBJECT] + [f"0x{i:040x}" for i in range(hops - 1)] + [BINANCE_DEPOSIT]
    return FundFlowPath(
        path=path, path_labels=path, hops=hops, total_amount_usd=volume,
        tx_count=tx_count, destination_entity=entity,
        association="direct" if hops <= 1 else "indirect",
    )


class TestScoringFeatures(unittest.TestCase):
    def setUp(self):
        self.engine = ScoringEngine()

    def test_weights_normalize_to_one(self):
        self.assertAlmostEqual(sum(self.engine.weights.values()), 1.0, places=6)

    def test_custom_weights_are_normalized(self):
        engine = ScoringEngine(weights={"directness": 2, "path_proximity": 2,
                                        "entity_strength": 2, "frequency": 2, "volume": 2})
        self.assertAlmostEqual(sum(engine.weights.values()), 1.0, places=6)
        self.assertAlmostEqual(engine.weights["directness"], 0.2, places=6)

    def test_zero_weights_rejected(self):
        with self.assertRaises(ValueError):
            ScoringEngine(weights={"directness": 0.0})

    def test_directness_decays_with_hops(self):
        values = [self.engine.feature_directness(fake_path(h, 1000, 10)) for h in (1, 2, 3, 4)]
        self.assertEqual(values[0], 100.0)
        self.assertEqual(values, sorted(values, reverse=True))

    def test_path_proximity_decays(self):
        self.assertEqual(self.engine.feature_path_proximity(1, 3), 100.0)
        self.assertGreater(self.engine.feature_path_proximity(2, 3),
                           self.engine.feature_path_proximity(3, 3))

    def test_entity_strength_uses_confidence_and_deposit_boost(self):
        deposit = self.engine.feature_entity_strength([fake_path(1, 100, 5, 0.8, True)])
        hot = self.engine.feature_entity_strength([fake_path(1, 100, 5, 0.8, False)])
        self.assertGreater(deposit, hot)
        self.assertAlmostEqual(hot, 80.0, places=4)

    def test_entity_strength_discounted_by_distance(self):
        near = self.engine.feature_entity_strength([fake_path(1, 100, 5, 0.8, False)])
        far = self.engine.feature_entity_strength([fake_path(3, 100, 5, 0.8, False)])
        self.assertGreater(near, far)

    def test_entity_strength_without_entity_is_zero(self):
        self.assertEqual(self.engine.feature_entity_strength([]), 0.0)

    def test_frequency_and_volume_are_capped(self):
        self.assertEqual(self.engine.feature_frequency(settings.FREQUENCY_CAP_TX * 10), 100.0)
        self.assertEqual(self.engine.feature_frequency(0), 0.0)
        self.assertEqual(self.engine.feature_volume(settings.VOLUME_CAP_USD * 10), 100.0)
        self.assertEqual(self.engine.feature_volume(0), 0.0)

    def test_score_is_bounded(self):
        candidate = self.engine.score_candidate(
            "binance", "Binance", "centralized_exchange",
            [fake_path(1, 10_000_000, 10_000)], 3,
        )
        self.assertLessEqual(candidate.score, 100.0)
        self.assertGreaterEqual(candidate.score, 0.0)

    def test_score_equals_weighted_sum(self):
        candidate = self.engine.score_candidate(
            "binance", "Binance", "centralized_exchange", [fake_path(2, 50_000, 20)], 3,
        )
        expected = sum(candidate.weighted_contributions.values())
        self.assertAlmostEqual(candidate.score, expected, places=6)

    def test_score_candidate_requires_paths(self):
        with self.assertRaises(ValueError):
            self.engine.score_candidate("binance", "Binance", "exchange", [], 3)

    def test_strength_bands(self):
        self.assertEqual(ScoringEngine.strength_label(95), "STRONG")
        self.assertEqual(ScoringEngine.strength_label(50), "MODERATE")
        self.assertEqual(ScoringEngine.strength_label(30), "WEAK")
        self.assertEqual(ScoringEngine.strength_label(5), "INSUFFICIENT")

    def test_explain_declares_not_a_probability(self):
        explanation = self.engine.explain()
        self.assertFalse(explanation["is_probability"])
        self.assertEqual(set(explanation["weights"]),
                         {"directness", "path_proximity", "entity_strength", "frequency", "volume"})


class TestScoringOnRealGraphs(unittest.TestCase):
    def test_direct_beats_indirect_for_equal_activity(self):
        _, _, _, direct_flows = pipeline([tx(SUBJECT, BINANCE_DEPOSIT, 500, h) for h in range(1, 11)])
        indirect = [tx(SUBJECT, HOP1, 500, h) for h in range(1, 11)]
        indirect += [tx(HOP1, COINBASE_DEPOSIT, 500, h) for h in range(11, 21)]
        _, _, _, indirect_flows = pipeline(indirect)
        direct_score = candidates_from(direct_flows)[0].score
        indirect_score = candidates_from(indirect_flows)[0].score
        self.assertGreater(direct_score, indirect_score)

    def test_shorter_path_scores_higher_than_longer(self):
        short = [tx(SUBJECT, HOP1, 400, h) for h in range(1, 9)]
        short += [tx(HOP1, BINANCE_DEPOSIT, 400, h) for h in range(9, 17)]
        long_ = [tx(SUBJECT, HOP1, 400, h) for h in range(1, 9)]
        long_ += [tx(HOP1, HOP2, 400, h) for h in range(9, 17)]
        long_ += [tx(HOP2, BINANCE_DEPOSIT, 400, h) for h in range(17, 24)]
        self.assertGreater(candidates_from(pipeline(short)[3])[0].score,
                           candidates_from(pipeline(long_)[3])[0].score)

    def test_multi_vasp_ranking_is_sorted_and_shows_alternatives(self):
        raw = [tx(SUBJECT, BINANCE_DEPOSIT, 900, h) for h in range(1, 13)]
        raw += [tx(SUBJECT, HOP1, 100, h) for h in range(13, 16)]
        raw += [tx(HOP1, COINBASE_DEPOSIT, 90, h) for h in range(16, 19)]
        flows = pipeline(raw)[3]
        engine = ScoringEngine()
        result = engine.rank(SUBJECT, "ethereum", candidates_from(flows, engine=engine))
        self.assertTrue(result.attribution_found)
        self.assertEqual(result.nearest_vasp.vasp_name, "Binance")
        scores = [c.score for c in result.candidates]
        self.assertEqual(scores, sorted(scores, reverse=True))
        self.assertGreaterEqual(len(result.candidates), 2)

    def test_no_candidates_means_no_attribution(self):
        engine = ScoringEngine()
        result = engine.rank(SUBJECT, "ethereum", [])
        self.assertFalse(result.attribution_found)
        self.assertIsNone(result.nearest_vasp)
        self.assertIn("NO_VASP_MATCH", result.reason)

    def test_below_minimum_score_is_not_reported_as_attribution(self):
        engine = ScoringEngine()
        weak = engine.score_candidate(
            "binance", "Binance", "centralized_exchange",
            [fake_path(6, 5.0, 1, confidence=0.05, deposit=False)], 6,
        )
        result = engine.rank(SUBJECT, "ethereum", [weak])
        self.assertLess(weak.score, settings.MIN_ATTRIBUTION_SCORE)
        self.assertFalse(result.attribution_found)
        self.assertIn("NO_STRONG_ASSOCIATION", result.reason)

    def test_close_scores_are_flagged_ambiguous(self):
        engine = ScoringEngine()
        a = engine.score_candidate("binance", "Binance", "exchange", [fake_path(2, 20_000, 12)], 3)
        b = engine.score_candidate("coinbase", "Coinbase", "exchange", [fake_path(2, 19_500, 11)], 3)
        result = engine.rank(SUBJECT, "ethereum", [a, b])
        self.assertIn("AMBIGUOUS", result.reason)


class TestRiskEngine(unittest.TestCase):
    def setUp(self):
        self.engine = RiskEngine()

    def assess(self, raw_txs, subject=SUBJECT):
        transactions, entities, graph, flows = pipeline(raw_txs, subject)
        return self.engine.assess(
            wallet=subject, chain="ethereum", transactions=transactions, graph=graph,
            entities=entities, flows=flows, provider="mock",
            data_origin="DEMO_SYNTHETIC", intelligence_available=False,
        )

    def test_clean_wallet_scores_low(self):
        result = self.assess([tx(SUBJECT, BINANCE_DEPOSIT, 500, h) for h in range(1, 5)])
        self.assertLess(result.risk_score, 30)
        self.assertIn(result.risk_level, ("MINIMAL", "LOW"))

    def test_mixer_exposure_raises_score(self):
        clean = self.assess([tx(SUBJECT, BINANCE_DEPOSIT, 500, h) for h in range(1, 5)])
        mixed = self.assess(
            [tx(SUBJECT, BINANCE_DEPOSIT, 500, h) for h in range(1, 5)]
            + [tx(SUBJECT, MIXER, 5000, h) for h in range(5, 9)]
        )
        self.assertGreater(mixed.risk_score, clean.risk_score)
        signals = {s.name: s for s in mixed.signals}
        self.assertGreater(signals["mixer_exposure"].value, 0)

    def test_sanctions_exposure_detected(self):
        result = self.assess([tx(SUBJECT, SANCTIONED, 20_000, h) for h in range(1, 5)])
        signals = {s.name: s for s in result.signals}
        self.assertGreater(signals["sanctions_exposure"].value, 0)
        self.assertGreaterEqual(result.risk_score, 25)

    def test_high_risk_service_detected(self):
        result = self.assess([tx(SUBJECT, P2P, 8_000, h) for h in range(1, 6)])
        signals = {s.name: s for s in result.signals}
        self.assertGreater(signals["high_risk_service"].value, 0)

    def test_rapid_movement_detected(self):
        raw = [tx(HOP1, SUBJECT, 10_000, 1, 0)]
        raw += [tx(SUBJECT, BINANCE_DEPOSIT, 9_500, 1, 10)]   # forwarded in 10 minutes
        result = self.assess(raw)
        signals = {s.name: s for s in result.signals}
        self.assertGreater(signals["rapid_movement"].value, 0)

    def test_slow_movement_not_flagged_as_rapid(self):
        raw = [tx(HOP1, SUBJECT, 10_000, 1, 0), tx(SUBJECT, BINANCE_DEPOSIT, 9_500, 20, 0)]
        result = self.assess(raw)
        signals = {s.name: s for s in result.signals}
        self.assertEqual(signals["rapid_movement"].value, 0.0)

    def test_fan_out_pattern_detected(self):
        raw = [tx(HOP1, SUBJECT, 60_000, 1)]
        raw += [tx(SUBJECT, f"0x{i:040x}", 5_000, i + 2) for i in range(1, 9)]
        result = self.assess(raw)
        signals = {s.name: s for s in result.signals}
        self.assertGreater(signals["suspicious_pattern"].value, 0)

    def test_all_signals_reported_with_status(self):
        result = self.assess([tx(SUBJECT, BINANCE_DEPOSIT, 100, 1)])
        names = {s.name for s in result.signals}
        self.assertEqual(names, {
            "high_risk_entity", "sanctions_exposure", "mixer_exposure",
            "suspicious_pattern", "high_risk_service", "rapid_movement",
        })
        for signal in result.signals:
            self.assertIn(signal.to_dict()["status"], ("AVAILABLE", "UNAVAILABLE"))

    def test_score_bounded_and_banded(self):
        result = self.assess(
            [tx(SUBJECT, MIXER, 50_000, 1), tx(SUBJECT, SANCTIONED, 50_000, 2),
             tx(SUBJECT, P2P, 50_000, 3)]
        )
        self.assertLessEqual(result.risk_score, 100.0)
        self.assertIn(result.risk_level, ("CRITICAL", "HIGH", "MEDIUM", "LOW", "MINIMAL"))

    def test_empty_wallet_scores_zero(self):
        result = self.assess([])
        self.assertEqual(result.risk_score, 0.0)
        self.assertEqual(result.risk_level, "MINIMAL")

    def test_note_flags_missing_intelligence_provider(self):
        result = self.assess([tx(SUBJECT, BINANCE_DEPOSIT, 100, 1)])
        self.assertIn("No commercial intelligence provider", result.note)
        self.assertIn("not a probability", result.note)

    def test_explain_declares_unavailable_policy(self):
        explanation = self.engine.explain()
        self.assertFalse(explanation["is_probability"])
        self.assertIn("never fabricated", explanation["unavailable_signal_policy"])


class TestEvidenceGeneration(unittest.TestCase):
    def test_evidence_links_to_real_transactions_with_provenance(self):
        raw = [tx(SUBJECT, BINANCE_DEPOSIT, 900, h) for h in range(1, 13)]
        transactions, _, graph, flows = pipeline(raw)
        candidate = candidates_from(flows)[0]
        service = EvidenceService("mock", "DEMO_SYNTHETIC", "mock_dataset:test")
        tx_index = {t.tx_hash: t for t in transactions}
        evidence = service.build_for_candidate(candidate, graph, tx_index)

        kinds = {item.kind for item in evidence}
        self.assertIn("fund_flow_path", kinds)
        self.assertIn("entity_label", kinds)
        self.assertIn("interaction_activity", kinds)
        self.assertIn("supporting_transactions", kinds)
        self.assertIn("score_breakdown", kinds)

        supporting = next(i for i in evidence if i.kind == "supporting_transactions")
        for tx_hash in supporting.tx_hashes:
            self.assertIn(tx_hash, tx_index)          # no fabricated hashes

        for item in evidence:
            self.assertTrue(item.provenance)
            for provenance in item.provenance:
                self.assertEqual(provenance.data_origin, "DEMO_SYNTHETIC")
                self.assertTrue(provenance.reason)
                self.assertTrue(provenance.retrieved_at)

    def test_provenance_deduplicated(self):
        raw = [tx(SUBJECT, BINANCE_DEPOSIT, 900, h) for h in range(1, 6)]
        transactions, _, graph, flows = pipeline(raw)
        candidate = candidates_from(flows)[0]
        service = EvidenceService("mock", "DEMO_SYNTHETIC", "mock_dataset:test")
        evidence = service.build_for_candidate(
            candidate, graph, {t.tx_hash: t for t in transactions}
        )
        collected = EvidenceService.collect_provenance(evidence + evidence)
        keys = [(p.provider, p.source, p.address, p.tx_hash, p.reason) for p in collected]
        self.assertEqual(len(keys), len(set(keys)))

    def test_direct_path_evidence_is_strong(self):
        transactions, _, graph, flows = pipeline(
            [tx(SUBJECT, BINANCE_DEPOSIT, 900, h) for h in range(1, 6)]
        )
        candidate = candidates_from(flows)[0]
        service = EvidenceService("mock", "DEMO_SYNTHETIC", "mock_dataset:test")
        evidence = service.build_for_candidate(
            candidate, graph, {t.tx_hash: t for t in transactions}
        )
        path_evidence = next(i for i in evidence if i.kind == "fund_flow_path")
        self.assertEqual(path_evidence.strength, "STRONG")
        self.assertIn("Direct", path_evidence.description)


if __name__ == "__main__":
    unittest.main(verbosity=2)
