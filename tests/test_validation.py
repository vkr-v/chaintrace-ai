"""Tests: wallet validation, chain validation and transaction normalization."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import context  # noqa: F401  (sets up sys.path + test environment)

from app.core.exceptions import (  # noqa: E402
    InvalidRequestError,
    InvalidWalletError,
    UnsupportedChainError,
)
from app.utils.formatting import clamp, format_usd, parse_iso, short_address  # noqa: E402
from app.utils.normalization import (  # noqa: E402
    build_timeline,
    build_wallet_summary,
    normalize_entity,
    normalize_transaction,
    normalize_transactions,
)
from app.utils.validators import (  # noqa: E402
    is_valid_wallet,
    normalize_chain,
    validate_case_id,
    validate_max_hops,
    validate_wallet,
)

VALID = "0xA1000000000000000000000000000000000000C1"


class TestWalletValidation(unittest.TestCase):
    def test_valid_address_is_lowercased(self):
        self.assertEqual(validate_wallet(VALID, "ethereum"), VALID.lower())

    def test_whitespace_is_trimmed(self):
        self.assertEqual(validate_wallet(f"  {VALID}  ", "ethereum"), VALID.lower())

    def test_rejects_bad_addresses(self):
        for bad in ["", None, "0x123", "abc", VALID + "ff", "0x" + "z" * 40]:
            with self.subTest(bad=bad):
                with self.assertRaises(InvalidWalletError):
                    validate_wallet(bad, "ethereum")

    def test_is_valid_wallet_helper(self):
        self.assertTrue(is_valid_wallet(VALID))
        self.assertFalse(is_valid_wallet("0xnope"))

    def test_transaction_hash_is_rejected_with_a_specific_hint(self):
        """A 64-hex tx hash is the most common paste mistake; say so plainly."""
        tx_hash = "0xaba461241ec1908d169941ba9ac557ce14e67c02b081e9447884cc0d7a1d75d7"
        with self.assertRaises(InvalidWalletError) as ctx:
            validate_wallet(tx_hash, "ethereum")
        message = str(ctx.exception)
        self.assertIn("TRANSACTION HASH", message)
        self.assertIn("64 hex characters", message)
        self.assertEqual(ctx.exception.details["length"], 66)

    def test_missing_prefix_hint(self):
        with self.assertRaises(InvalidWalletError) as ctx:
            validate_wallet("a" * 40, "ethereum")
        self.assertIn("missing the '0x' prefix", str(ctx.exception))

    def test_non_hex_hint(self):
        with self.assertRaises(InvalidWalletError) as ctx:
            validate_wallet("0x" + "z" * 40, "ethereum")
        self.assertIn("non-hexadecimal", str(ctx.exception))

    def test_wrong_length_hint(self):
        with self.assertRaises(InvalidWalletError) as ctx:
            validate_wallet("0x" + "a" * 39, "ethereum")
        self.assertIn("39 hex characters instead of 40", str(ctx.exception))


class TestChainValidation(unittest.TestCase):
    def test_aliases_resolve_to_ethereum(self):
        for alias in ["ethereum", "ETH", "eth", " Mainnet ", "erc20"]:
            with self.subTest(alias=alias):
                self.assertEqual(normalize_chain(alias), "ethereum")

    def test_known_but_unsupported_chain_is_explicit(self):
        for chain in ["bitcoin", "tron", "solana", "polygon", "bnb"]:
            with self.subTest(chain=chain):
                with self.assertRaises(UnsupportedChainError) as ctx:
                    normalize_chain(chain)
                self.assertIn("NOT SUPPORTED", str(ctx.exception))

    def test_unknown_chain_rejected(self):
        with self.assertRaises(UnsupportedChainError):
            normalize_chain("dogechain")
        with self.assertRaises(UnsupportedChainError):
            normalize_chain("")


class TestRequestValidation(unittest.TestCase):
    def test_case_id_rules(self):
        self.assertEqual(validate_case_id(" CASE-001 "), "CASE-001")
        self.assertEqual(validate_case_id("SAHYOG.2026_01"), "SAHYOG.2026_01")
        for bad in [None, "", "ab", "case id", "case/001", "x" * 70]:
            with self.subTest(bad=bad):
                with self.assertRaises(InvalidRequestError):
                    validate_case_id(bad)

    def test_max_hops_is_capped(self):
        self.assertEqual(validate_max_hops(None, 3), 3)
        self.assertEqual(validate_max_hops(2, 3), 2)
        self.assertEqual(validate_max_hops(99, 3), 3)
        with self.assertRaises(InvalidRequestError):
            validate_max_hops(0, 3)
        with self.assertRaises(InvalidRequestError):
            validate_max_hops("two", 3)


class TestNormalization(unittest.TestCase):
    def test_provider_field_aliases_are_mapped(self):
        raw = {
            "hash": "0xdeadbeef",
            "from": "0xAAA0000000000000000000000000000000000001",
            "to": "0xBBB0000000000000000000000000000000000002",
            "asset": "USDT",
            "value": "1500.5",
            "block_timestamp": "2026-06-01T10:00:00Z",
            "blockNum": 123,
        }
        tx = normalize_transaction(raw, "ethereum", "alchemy", "LIVE_PROVIDER",
                                   subject="0xaaa0000000000000000000000000000000000001")
        self.assertEqual(tx.tx_hash, "0xdeadbeef")
        self.assertEqual(tx.from_address, "0xaaa0000000000000000000000000000000000001")
        self.assertEqual(tx.to_address, "0xbbb0000000000000000000000000000000000002")
        self.assertEqual(tx.token, "USDT")
        self.assertEqual(tx.amount, 1500.5)
        self.assertEqual(tx.amount_usd, 1500.5)
        self.assertEqual(tx.timestamp, "2026-06-01T10:00:00Z")
        self.assertEqual(tx.direction, "out")
        self.assertEqual(tx.provider, "alchemy")
        self.assertEqual(tx.data_origin, "LIVE_PROVIDER")

    def test_incoming_direction(self):
        tx = normalize_transaction(
            {"from": "0x" + "1" * 40, "to": "0x" + "2" * 40, "amount": 5},
            "ethereum", "mock", "DEMO_SYNTHETIC", subject="0x" + "2" * 40,
        )
        self.assertEqual(tx.direction, "in")

    def test_malformed_records_are_skipped_not_fatal(self):
        raws = [
            {"from": "0x" + "1" * 40},                      # missing 'to'
            {"to": "0x" + "2" * 40},                        # missing 'from'
            "not-a-dict",
            {"from": "0x" + "1" * 40, "to": "0x" + "2" * 40, "amount": 1,
             "timestamp": "2026-06-01T00:00:00Z"},
        ]
        txs = normalize_transactions(raws, "ethereum", "mock")
        self.assertEqual(len(txs), 1)

    def test_transactions_sorted_and_limited(self):
        raws = [
            {"from": "0x" + "1" * 40, "to": "0x" + "2" * 40, "amount": 1,
             "timestamp": f"2026-06-0{i}T00:00:00Z"}
            for i in (3, 1, 2)
        ]
        txs = normalize_transactions(raws, "ethereum", "mock")
        self.assertEqual([t.timestamp[:10] for t in txs],
                         ["2026-06-01", "2026-06-02", "2026-06-03"])
        self.assertEqual(len(normalize_transactions(raws, "ethereum", "mock", limit=2)), 2)

    def test_wallet_summary_totals(self):
        subject = "0x" + "a" * 40
        other = "0x" + "b" * 40
        txs = normalize_transactions(
            [
                {"from": other, "to": subject, "amount": 100, "amount_usd": 100,
                 "timestamp": "2026-06-01T00:00:00Z"},
                {"from": subject, "to": other, "amount": 40, "amount_usd": 40,
                 "timestamp": "2026-06-02T00:00:00Z"},
            ],
            "ethereum", "mock", subject=subject,
        )
        summary = build_wallet_summary(subject, "ethereum", txs, "mock", "DEMO_SYNTHETIC")
        self.assertEqual(summary.tx_count, 2)
        self.assertEqual(summary.total_in_usd, 100)
        self.assertEqual(summary.total_out_usd, 40)
        self.assertEqual(summary.first_seen, "2026-06-01T00:00:00Z")
        self.assertEqual(summary.last_seen, "2026-06-02T00:00:00Z")

    def test_timeline_is_chronological(self):
        subject = "0x" + "a" * 40
        txs = normalize_transactions(
            [{"from": subject, "to": "0x" + "b" * 40, "amount": 1,
              "timestamp": f"2026-06-1{i}T00:00:00Z"} for i in (5, 1, 3)],
            "ethereum", "mock", subject=subject,
        )
        timeline = build_timeline(txs)
        stamps = [item["timestamp"] for item in timeline]
        self.assertEqual(stamps, sorted(stamps))

    def test_entity_normalization_defaults_to_unknown(self):
        entity = normalize_entity(None, "0x" + "c" * 40, "ethereum", "trm")
        self.assertEqual(entity.entity_type, "unknown")
        self.assertFalse(entity.is_labelled)
        labelled = normalize_entity(
            {"type": "vasp", "name": "Binance", "vasp_id": "binance", "confidence": 0.9},
            "0x" + "c" * 40, "ethereum", "trm",
        )
        self.assertTrue(labelled.is_labelled)
        self.assertEqual(labelled.name, "Binance")
        self.assertEqual(labelled.confidence, 0.9)


class TestFormatting(unittest.TestCase):
    def test_clamp(self):
        self.assertEqual(clamp(150), 100.0)
        self.assertEqual(clamp(-5), 0.0)
        self.assertEqual(clamp(42.5), 42.5)

    def test_format_usd(self):
        self.assertEqual(format_usd(2_500_000), "$2.50M")
        self.assertEqual(format_usd(84_000), "$84.0K")
        self.assertTrue(format_usd(12.5).startswith("$12.5"))

    def test_parse_iso_handles_z_suffix(self):
        parsed = parse_iso("2026-06-01T10:00:00Z")
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed.year, 2026)
        self.assertIsNone(parse_iso("not-a-date"))
        self.assertIsNone(parse_iso(None))

    def test_short_address(self):
        self.assertEqual(short_address("0x1234567890abcdef1234567890abcdef12345678"),
                         "0x123456...345678")


if __name__ == "__main__":
    unittest.main(verbosity=2)
