"""Phase 2 + 3 tests: provider reliability and honest USD valuation.

No network is used. HTTP behaviour is simulated by patching
``urllib.request.urlopen`` inside the provider base module, which lets us assert
the retry policy, the error classification and the backoff bounds precisely.
"""

from __future__ import annotations

import asyncio
import io
import json
import socket
import sys
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import context  # noqa: F401

from app.core.constants import DATA_LIVE, STATE_ERROR, STATE_NOT_CONFIGURED  # noqa: E402
from app.models.transaction import Transaction  # noqa: E402
from app.providers import errors as err  # noqa: E402
from app.providers.base import IntelligenceProvider, ProviderResult  # noqa: E402
from app.providers.errors import ProviderRequestError  # noqa: E402
from app.providers.registry import get_provider, provider_status_report  # noqa: E402
from app.services.valuation import (  # noqa: E402
    VALUATION_AVAILABLE,
    VALUATION_PROXY_CURRENT,
    VALUATION_UNAVAILABLE,
    HistoricalPrice,
    TokenAmount,
    ValuationService,
)
from app.utils.normalization import normalize_transaction  # noqa: E402


class FakeResponse(io.BytesIO):
    def __init__(self, payload, status=200):
        body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        super().__init__(body)
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()
        return False


class Probe(IntelligenceProvider):
    """Bare provider used to exercise the shared HTTP helper."""

    name = "probe"
    requires_api_key = False


def run(coro):
    return asyncio.run(coro)


# --------------------------------------------------------------- classification
class TestErrorClassification(unittest.TestCase):
    def test_status_mapping(self):
        cases = {
            400: err.AUTH, 401: err.AUTH, 403: err.AUTH,
            404: err.NOT_FOUND, 429: err.RATE_LIMIT,
            500: err.SERVER, 503: err.SERVER, 599: err.SERVER,
            418: err.UNKNOWN,
        }
        for status, expected in cases.items():
            with self.subTest(status=status):
                self.assertIs(err.classify_status(status), expected)

    def test_auth_is_permanent_and_not_retryable(self):
        self.assertTrue(err.AUTH.permanent)
        self.assertFalse(err.AUTH.retryable)
        self.assertEqual(err.AUTH.state, STATE_NOT_CONFIGURED)

    def test_transient_classes_are_retryable(self):
        for cls in (err.RATE_LIMIT, err.SERVER, err.TIMEOUT, err.NETWORK):
            with self.subTest(cls=cls.code):
                self.assertTrue(cls.retryable)
                self.assertFalse(cls.permanent)

    def test_malformed_and_empty_are_not_retryable(self):
        self.assertFalse(err.MALFORMED.retryable)
        self.assertFalse(err.EMPTY.retryable)

    def test_exception_mapping(self):
        self.assertIs(err.classify_exception(socket.timeout()), err.TIMEOUT)
        self.assertIs(err.classify_exception(TimeoutError()), err.TIMEOUT)
        self.assertIs(
            err.classify_exception(urllib.error.URLError("connection refused")),
            err.NETWORK,
        )
        self.assertIs(
            err.classify_exception(urllib.error.URLError(socket.timeout())), err.TIMEOUT
        )
        self.assertIs(
            err.classify_exception(json.JSONDecodeError("x", "y", 0)), err.MALFORMED
        )
        http = urllib.error.HTTPError("u", 429, "rate", None, None)
        self.assertIs(err.classify_exception(http), err.RATE_LIMIT)

    def test_request_error_serialises(self):
        exc = ProviderRequestError("probe", err.RATE_LIMIT, "slow down", status=429, attempts=3)
        data = exc.to_dict()
        self.assertEqual(data["error_class"], "RATE_LIMIT")
        self.assertTrue(data["retryable"])
        self.assertEqual(data["attempts"], 3)
        self.assertEqual(data["status"], 429)


# ------------------------------------------------------------------ retry logic
class TestRetryPolicy(unittest.TestCase):
    def setUp(self):
        self.sleeps = []

    def _patched(self, side_effect):
        return mock.patch("app.providers.base.urllib.request.urlopen", side_effect=side_effect)

    def test_success_first_attempt_no_retry(self):
        with self._patched([FakeResponse({"ok": 1})]) as opener:
            data = Probe()._request_json("https://x/api")
        self.assertEqual(data, {"ok": 1})
        self.assertEqual(opener.call_count, 1)

    def test_permanent_auth_error_not_retried(self):
        failure = urllib.error.HTTPError("u", 401, "unauthorized", None, None)
        with self._patched([failure, FakeResponse({"ok": 1})]) as opener:
            with self.assertRaises(ProviderRequestError) as ctx:
                Probe()._request_json("https://x/api")
        self.assertEqual(opener.call_count, 1)         # no second attempt
        self.assertEqual(ctx.exception.error_class.code, "AUTH")
        self.assertTrue(ctx.exception.permanent)

    def test_rate_limit_is_retried_then_succeeds(self):
        failure = urllib.error.HTTPError("u", 429, "rate", None, None)
        with mock.patch("time.sleep") as sleeper:
            with self._patched([failure, FakeResponse({"ok": 2})]) as opener:
                data = Probe()._request_json("https://x/api", max_retries=2)
        self.assertEqual(data, {"ok": 2})
        self.assertEqual(opener.call_count, 2)
        self.assertEqual(sleeper.call_count, 1)

    def test_retries_are_bounded(self):
        failure = urllib.error.HTTPError("u", 503, "unavailable", None, None)
        with mock.patch("time.sleep"):
            with self._patched([failure] * 10) as opener:
                with self.assertRaises(ProviderRequestError) as ctx:
                    Probe()._request_json("https://x/api", max_retries=2)
        self.assertEqual(opener.call_count, 3)          # 1 initial + 2 retries
        self.assertEqual(ctx.exception.attempts, 3)

    def test_backoff_is_exponential_and_capped(self):
        failure = urllib.error.HTTPError("u", 500, "boom", None, None)
        with mock.patch("time.sleep") as sleeper:
            with self._patched([failure] * 10):
                with self.assertRaises(ProviderRequestError):
                    Probe()._request_json("https://x/api", max_retries=4)
        delays = [call.args[0] for call in sleeper.call_args_list]
        self.assertEqual(delays, sorted(delays))        # non-decreasing
        self.assertGreater(delays[-1], delays[0])       # actually grows
        from app.core.config import settings
        for delay in delays:
            self.assertLessEqual(delay, settings.PROVIDER_RETRY_MAX_DELAY)

    def test_timeout_is_retried(self):
        with mock.patch("time.sleep"):
            with self._patched([socket.timeout(), FakeResponse({"ok": 3})]) as opener:
                data = Probe()._request_json("https://x/api", max_retries=1)
        self.assertEqual(data, {"ok": 3})
        self.assertEqual(opener.call_count, 2)

    def test_malformed_json_raises_without_retry(self):
        with self._patched([FakeResponse(b"not json"), FakeResponse({"ok": 1})]) as opener:
            with self.assertRaises(ProviderRequestError) as ctx:
                Probe()._request_json("https://x/api", max_retries=2)
        self.assertEqual(ctx.exception.error_class.code, "MALFORMED")
        self.assertEqual(opener.call_count, 1)

    def test_empty_body_is_classified(self):
        with self._patched([FakeResponse(b"")]):
            with self.assertRaises(ProviderRequestError) as ctx:
                Probe()._request_json("https://x/api")
        self.assertEqual(ctx.exception.error_class.code, "EMPTY")

    def test_list_response_is_wrapped(self):
        with self._patched([FakeResponse([1, 2, 3])]):
            data = Probe()._request_json("https://x/api")
        self.assertEqual(data, {"result": [1, 2, 3]})

    def test_api_key_never_appears_in_error_message(self):
        secret = "SUPERSECRETKEY123"
        provider = Probe(api_key=secret)
        failure = urllib.error.HTTPError("u", 401, "unauthorized", None, None)
        with self._patched([failure]):
            with self.assertRaises(ProviderRequestError) as ctx:
                provider._request_json(f"https://x/api?apikey={secret}")
        self.assertNotIn(secret, ctx.exception.message)
        self.assertNotIn(secret, json.dumps(ctx.exception.to_dict()))


# ------------------------------------------------------- classified ProviderResult
class TestProviderResultClassification(unittest.TestCase):
    def test_error_carries_classification(self):
        result = ProviderResult.error(
            "probe", "rate limited", error_class="RATE_LIMIT",
            retryable=True, permanent=False, attempts=3, status=429,
        )
        self.assertEqual(result.state, STATE_ERROR)
        self.assertEqual(result.error_class, "RATE_LIMIT")
        self.assertTrue(result.retryable)
        self.assertFalse(result.permanent)
        self.assertEqual(result.meta["attempts"], 3)

    def test_from_request_error(self):
        exc = ProviderRequestError("probe", err.AUTH, "bad key", status=403)
        result = ProviderResult.from_request_error(exc)
        self.assertEqual(result.state, STATE_NOT_CONFIGURED)
        self.assertEqual(result.error_class, "AUTH")
        self.assertTrue(result.permanent)

    def test_plain_ok_result_has_no_classification(self):
        result = ProviderResult.ok_result([], "probe", "src", DATA_LIVE)
        self.assertEqual(result.error_class, "")
        self.assertFalse(result.retryable)


# ------------------------------------------------------ declared capabilities
class TestDeclaredCapabilities(unittest.TestCase):
    def test_every_adapter_declares_capabilities(self):
        required = {
            "pagination", "token_transfers", "native_transfers", "usd_pricing",
            "block_timestamps", "recursive_expansion", "rate_limit",
            "max_records_per_request", "timeout_seconds", "max_retries",
        }
        for entry in provider_status_report():
            with self.subTest(provider=entry["provider"]):
                self.assertIn("declared_capabilities", entry)
                self.assertEqual(required, set(entry["declared_capabilities"]))

    def test_alchemy_does_not_claim_usd_pricing(self):
        """Alchemy's transfers endpoint returns no prices; do not claim otherwise."""
        self.assertFalse(get_provider("alchemy").supports_usd_pricing)

    def test_etherscan_claims_pricing_and_pagination(self):
        provider = get_provider("etherscan")
        self.assertTrue(provider.supports_usd_pricing)
        self.assertTrue(provider.supports_pagination)
        self.assertTrue(provider.supports_token_transfers)
        self.assertIn("3 calls/second", provider.rate_limit_note)

    def test_no_adapter_claims_provider_side_recursion(self):
        for entry in provider_status_report():
            with self.subTest(provider=entry["provider"]):
                self.assertFalse(entry["declared_capabilities"]["recursive_expansion"])


# ------------------------------------------------------------------- valuation
class TestValuation(unittest.TestCase):
    def test_stablecoin_valued_at_peg(self):
        result = ValuationService().value(TokenAmount(1500.0, "USDT"))
        self.assertEqual(result.status, VALUATION_AVAILABLE)
        self.assertEqual(result.usd, 1500.0)
        self.assertEqual(result.method, "stablecoin_peg")

    def test_unknown_token_is_unavailable_not_zero(self):
        """The core Phase 3 rule: 1000 SHIB is not $1000, and it is not $0 either."""
        result = ValuationService().value(TokenAmount(1000.0, "SHIB"))
        self.assertEqual(result.status, VALUATION_UNAVAILABLE)
        self.assertIsNone(result.usd)
        self.assertIsNot(result.usd, 0.0)
        self.assertEqual(result.token.amount, 1000.0)     # amount preserved
        self.assertFalse(result.available)

    def test_native_uses_current_spot_as_labelled_proxy(self):
        service = ValuationService(native_price=3000.0, native_price_source="test_feed")
        result = service.value(TokenAmount(2.0, "ETH"), timestamp="2024-01-01T00:00:00Z")
        self.assertEqual(result.status, VALUATION_PROXY_CURRENT)
        self.assertEqual(result.usd, 6000.0)
        self.assertTrue(result.is_proxy)
        self.assertTrue(result.price.is_current_spot)
        self.assertIn("approximate", result.note)

    def test_proxy_can_be_disabled(self):
        service = ValuationService(native_price=3000.0, allow_current_proxy=False)
        result = service.value(TokenAmount(2.0, "ETH"), timestamp="2024-01-01T00:00:00Z")
        self.assertEqual(result.status, VALUATION_UNAVAILABLE)
        self.assertIsNone(result.usd)

    def test_historical_price_preferred_over_spot(self):
        service = ValuationService(native_price=3000.0)
        historical = HistoricalPrice("ETH", 1200.0, "archive_feed", "2022-06-01T00:00:00Z")
        result = service.value(TokenAmount(2.0, "ETH"), historical_price=historical)
        self.assertEqual(result.usd, 2400.0)
        self.assertEqual(result.status, VALUATION_AVAILABLE)
        self.assertEqual(result.method, "historical_price")
        self.assertFalse(result.price.is_current_spot)

    def test_no_native_price_means_unavailable(self):
        result = ValuationService(native_price=None).value(TokenAmount(2.0, "ETH"))
        self.assertEqual(result.status, VALUATION_UNAVAILABLE)
        self.assertIsNone(result.usd)

    def test_coverage_summary(self):
        service = ValuationService(native_price=2000.0)
        valuations = [
            service.value(TokenAmount(100.0, "USDC")),
            service.value(TokenAmount(1.0, "ETH")),
            service.value(TokenAmount(5.0, "SHIB")),
        ]
        coverage = ValuationService.coverage(valuations)
        self.assertEqual(coverage["records"], 3)
        self.assertEqual(coverage["priced"], 2)
        self.assertEqual(coverage["unpriced"], 1)
        self.assertEqual(coverage["proxy_priced"], 1)
        self.assertEqual(coverage["status"], "PARTIAL")
        self.assertEqual(coverage["total_usd"], 2100.0)

    def test_coverage_all_unpriced(self):
        service = ValuationService()
        coverage = ValuationService.coverage([service.value(TokenAmount(1.0, "SHIB"))])
        self.assertEqual(coverage["status"], VALUATION_UNAVAILABLE)
        self.assertEqual(coverage["priced"], 0)

    def test_valuation_serialises(self):
        result = ValuationService().value(TokenAmount(10.0, "DAI"))
        data = result.to_dict()
        self.assertEqual(data["status"], VALUATION_AVAILABLE)
        self.assertEqual(data["usd"], 10.0)
        self.assertIn("token", data)


# -------------------------------------------------- Transaction USD semantics
class TestTransactionUsdSemantics(unittest.TestCase):
    @staticmethod
    def _tx(amount_usd):
        return Transaction(
            tx_hash="0x1", chain="ethereum",
            from_address="0x" + "a" * 40, to_address="0x" + "b" * 40,
            token="SHIB", amount=1000.0, amount_usd=amount_usd,
            timestamp="2026-06-01T00:00:00Z",
        )

    def test_none_usd_is_unavailable(self):
        tx = self._tx(None)
        self.assertFalse(tx.usd_available)
        self.assertEqual(tx.usd_or_zero, 0.0)
        self.assertIsNone(tx.to_dict()["amount_usd"])

    def test_zero_usd_is_still_available(self):
        """An explicit $0 valuation is a claim; None is an absence. Keep them apart."""
        tx = self._tx(0.0)
        self.assertTrue(tx.usd_available)
        self.assertEqual(tx.to_dict()["amount_usd"], 0.0)

    def test_normalization_preserves_explicit_none(self):
        tx = normalize_transaction(
            {"from": "0x" + "a" * 40, "to": "0x" + "b" * 40,
             "amount": 1000.0, "amount_usd": None, "token": "SHIB",
             "timestamp": "2026-06-01T00:00:00Z"},
            "ethereum", "etherscan", DATA_LIVE,
        )
        self.assertIsNone(tx.amount_usd)
        self.assertEqual(tx.valuation_status, VALUATION_UNAVAILABLE)

    def test_normalization_defaults_amount_when_no_usd_field(self):
        """Mock data carries no USD field and is denominated in USD by design."""
        tx = normalize_transaction(
            {"from": "0x" + "a" * 40, "to": "0x" + "b" * 40, "amount": 250.0},
            "ethereum", "mock",
        )
        self.assertEqual(tx.amount_usd, 250.0)
        self.assertEqual(tx.valuation_status, VALUATION_AVAILABLE)

    def test_normalization_respects_provider_valuation_status(self):
        tx = normalize_transaction(
            {"from": "0x" + "a" * 40, "to": "0x" + "b" * 40, "amount": 2.0,
             "amount_usd": 6000.0, "valuation_status": VALUATION_PROXY_CURRENT,
             "valuation_method": "current_spot_proxy", "token": "ETH"},
            "ethereum", "etherscan", DATA_LIVE,
        )
        self.assertEqual(tx.valuation_status, VALUATION_PROXY_CURRENT)
        self.assertEqual(tx.valuation_method, "current_spot_proxy")


# --------------------------------------------------------- graph USD coverage
class TestGraphUsdCoverage(unittest.TestCase):
    def test_edge_tracks_unpriced_transfers(self):
        from app.engines.graph_engine import GraphEngine

        a, b = "0x" + "a" * 40, "0x" + "b" * 40
        transactions = [
            Transaction("0x1", "ethereum", a, b, "USDT", 100, 100.0, "2026-06-01T01:00:00Z"),
            Transaction("0x2", "ethereum", a, b, "SHIB", 999, None, "2026-06-01T02:00:00Z",
                        valuation_status=VALUATION_UNAVAILABLE),
        ]
        graph = GraphEngine().build(a, "ethereum", transactions, {})
        edge = graph.edges[f"{a}->{b}"]
        self.assertEqual(edge.tx_count, 2)
        self.assertEqual(edge.total_amount_usd, 100.0)     # unpriced adds nothing
        self.assertEqual(edge.unpriced_tx_count, 1)
        self.assertEqual(edge.to_dict()["usd_coverage"], 0.5)


# ------------------------------------------------------------------- fallback
class TestFallbackChain(unittest.TestCase):
    def test_chain_parsing_excludes_primary_and_mock(self):
        from app.core.config import settings
        from app.services.transaction_service import TransactionService

        with mock.patch.object(settings, "PROVIDER_FALLBACK_CHAIN", "etherscan, alchemy, mock"):
            self.assertEqual(
                TransactionService._fallback_chain("etherscan"), ["alchemy"]
            )
            self.assertEqual(
                TransactionService._fallback_chain("alchemy"), ["etherscan"]
            )

    def test_empty_chain_yields_no_fallback(self):
        from app.core.config import settings
        from app.services.transaction_service import TransactionService

        with mock.patch.object(settings, "PROVIDER_FALLBACK_CHAIN", ""):
            self.assertEqual(TransactionService._fallback_chain("etherscan"), [])

    def test_classification_suffix_is_readable(self):
        from app.services.transaction_service import TransactionService

        result = ProviderResult.error(
            "p", "m", error_class="RATE_LIMIT", retryable=True
        )
        self.assertEqual(
            TransactionService._classification(result), " (RATE_LIMIT, retryable)"
        )
        self.assertEqual(
            TransactionService._classification(ProviderResult.no_data("p", "s")), ""
        )

    def test_mock_fallback_can_be_disabled(self):
        """With FALLBACK_TO_MOCK off, a failure is reported, not masked."""
        from app.core.config import settings
        from app.services.transaction_service import TransactionService

        class FailingProvider(IntelligenceProvider):
            name = "failing"
            requires_api_key = False

            async def get_transactions(self, wallet, chain):
                return ProviderResult.error(
                    self.name, "upstream down", error_class="SERVER", retryable=True
                )

        service = TransactionService(provider=FailingProvider())
        with mock.patch.object(settings, "FALLBACK_TO_MOCK", False), \
             mock.patch.object(settings, "CACHE_ENABLED", False), \
             mock.patch.object(settings, "PROVIDER_FALLBACK_CHAIN", ""):
            dataset = run(service.fetch_wallet_dataset("0x" + "a" * 40, "ethereum"))
        self.assertTrue(dataset.is_empty)
        self.assertFalse(dataset.fell_back_to_mock)
        self.assertTrue(any("FALLBACK_TO_MOCK is disabled" in w for w in dataset.warnings))

    def test_mock_fallback_when_enabled(self):
        from app.core.config import settings
        from app.services.transaction_service import TransactionService

        class FailingProvider(IntelligenceProvider):
            name = "failing"
            requires_api_key = False

            async def get_transactions(self, wallet, chain):
                return ProviderResult.error(self.name, "down", error_class="SERVER")

        service = TransactionService(provider=FailingProvider())
        with mock.patch.object(settings, "FALLBACK_TO_MOCK", True), \
             mock.patch.object(settings, "CACHE_ENABLED", False), \
             mock.patch.object(settings, "PROVIDER_FALLBACK_CHAIN", ""):
            dataset = run(service.fetch_wallet_dataset(
                context.DEMO_WALLETS["CASE-001"], "ethereum"
            ))
        self.assertTrue(dataset.fell_back_to_mock)
        self.assertEqual(dataset.provider, "mock")
        self.assertTrue(any("SYNTHETIC" in w for w in dataset.warnings))


class TestAlchemyValuation(unittest.TestCase):
    """Alchemy has no price feed: it must not equate token amounts to USD."""

    @staticmethod
    def _shape(asset, value, contract=None):
        from app.providers.alchemy import AlchemyProvider

        return AlchemyProvider._shape({
            "hash": "0xabc",
            "from": "0x" + "a" * 40,
            "to": "0x" + "b" * 40,
            "asset": asset,
            "value": value,
            "metadata": {"blockTimestamp": "2026-06-01T00:00:00Z"},
            "rawContract": {"address": contract},
            "blockNum": "0x10",
        })

    def test_eth_is_unpriced_not_equated_to_amount(self):
        item = self._shape("ETH", 2.5)
        self.assertIsNone(item["amount_usd"])
        self.assertEqual(item["amount"], 2.5)
        self.assertEqual(item["valuation_status"], VALUATION_UNAVAILABLE)

    def test_stablecoin_is_valued_at_peg(self):
        item = self._shape("USDC", 1200.0)
        self.assertEqual(item["amount_usd"], 1200.0)
        self.assertEqual(item["valuation_status"], VALUATION_AVAILABLE)

    def test_unknown_token_is_unpriced(self):
        item = self._shape("SHIB", 5_000_000.0)
        self.assertIsNone(item["amount_usd"])
        self.assertEqual(item["amount"], 5_000_000.0)


class TestValuationCoverageReporting(unittest.TestCase):
    def test_coverage_reports_unpriced_tokens(self):
        from app.services.attribution_service import AttributionService

        transactions = [
            Transaction("0x1", "ethereum", "0xa", "0xb", "USDT", 10, 10.0, "t"),
            Transaction("0x2", "ethereum", "0xa", "0xb", "SHIB", 99, None, "t",
                        valuation_status=VALUATION_UNAVAILABLE),
            Transaction("0x3", "ethereum", "0xa", "0xb", "SHIB", 88, None, "t",
                        valuation_status=VALUATION_UNAVAILABLE),
            Transaction("0x4", "ethereum", "0xa", "0xb", "ETH", 1, 3000.0, "t",
                        valuation_status=VALUATION_PROXY_CURRENT),
        ]
        coverage = AttributionService._valuation_coverage(transactions)
        self.assertEqual(coverage["records"], 4)
        self.assertEqual(coverage["priced"], 2)
        self.assertEqual(coverage["unpriced"], 2)
        self.assertEqual(coverage["proxy_priced"], 1)
        self.assertEqual(coverage["status"], "PARTIAL")
        self.assertEqual(coverage["unpriced_tokens"][0], {"token": "SHIB", "transfers": 2})

    def test_coverage_empty(self):
        from app.services.attribution_service import AttributionService

        self.assertEqual(AttributionService._valuation_coverage([])["status"], "NO_DATA")

    def test_coverage_all_priced(self):
        from app.services.attribution_service import AttributionService

        transactions = [Transaction("0x1", "ethereum", "0xa", "0xb", "USDT", 10, 10.0, "t")]
        self.assertEqual(
            AttributionService._valuation_coverage(transactions)["status"], "AVAILABLE"
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
