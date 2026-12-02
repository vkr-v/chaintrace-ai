"""MockProvider - mandatory demo data source.

Everything it returns is SYNTHETIC and is labelled ``DEMO_SYNTHETIC`` so that
mock data can never be mistaken for live blockchain data.

Two modes:
1. Curated demo cases (backend/app/data/demo_cases.json) matched by wallet
   address. These produce the deterministic SIH demo scenarios.
2. Any other valid address: a deterministic pseudo-random scenario derived from
   the address itself (same address always yields the same result).
"""

from __future__ import annotations

import hashlib
import json
import random
from datetime import timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..core.config import DATA_DIR
from ..core.constants import DATA_SYNTHETIC
from ..core.logging_config import get_logger
from ..utils.formatting import parse_iso
from .base import IntelligenceProvider, ProviderResult

log = get_logger("providers.mock")

DEMO_CASES_PATH = DATA_DIR / "demo_cases.json"


def _iso(base, hours: float) -> str:
    return (
        (base + timedelta(hours=hours))
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


class MockProvider(IntelligenceProvider):
    """Deterministic synthetic blockchain data provider."""

    name = "mock"
    kind = "blockchain_data"
    data_origin = DATA_SYNTHETIC
    requires_api_key = False
    supported_chains = ("ethereum",)
    documentation = "Internal ChainTrace AI synthetic dataset (no external API)."

    supports_pagination = False
    supports_token_transfers = True
    supports_native_transfers = True
    supports_usd_pricing = True          # synthetic amounts are USD by construction
    supports_block_timestamps = True
    supports_recursive_expansion = False
    rate_limit_note = "none (local dataset)"
    max_records_per_request = None

    def __init__(self, api_key: Optional[str] = None, dataset_path: Optional[Path] = None):
        super().__init__(api_key)
        self._dataset_path = dataset_path or DEMO_CASES_PATH
        self._dataset: Dict[str, Any] = self._load_dataset()
        self._cases_by_wallet: Dict[str, Dict[str, Any]] = {
            str(case["wallet"]).lower(): case
            for case in self._dataset.get("cases", [])
        }
        self._cases_by_id: Dict[str, Dict[str, Any]] = {
            str(case["case_id"]).upper(): case
            for case in self._dataset.get("cases", [])
        }
        #: Every address that appears inside a curated demo case.
        #:
        #: Curated cases are a CLOSED WORLD: the case definition already lists the
        #: complete synthetic flow, including all intermediaries. When recursive
        #: expansion later fetches one of those intermediaries, we must NOT invent
        #: a fresh generated scenario for it — doing so would fabricate VASP paths
        #: that the case author never declared, and would break the deliberate
        #: "no attribution" case. Such addresses therefore return NO_DATA.
        self._case_member_addresses: set = self._collect_case_addresses()

    def _collect_case_addresses(self) -> set:
        members = set()
        for case in self._dataset.get("cases", []):
            for key in ("paths", "risk_paths", "unlabelled_paths"):
                for path in case.get(key, []) or []:
                    target = path.get("target_address") or path.get("entity_address")
                    if target:
                        members.add(str(target).lower())
                    for hop in path.get("intermediaries", []) or []:
                        members.add(str(hop).lower())
            if case.get("rapid_movement"):
                members.add("0xad09000000000000000000000000000000000409")
        source = self._dataset.get("unknown_source_address")
        if source:
            members.add(str(source).lower())
        return members

    # ------------------------------------------------------------- dataset ---
    def _load_dataset(self) -> Dict[str, Any]:
        try:
            return json.loads(self._dataset_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            log.error("Demo dataset missing at %s", self._dataset_path)
            return {"cases": []}
        except json.JSONDecodeError as exc:
            log.error("Demo dataset is invalid JSON: %s", exc)
            return {"cases": []}

    @property
    def base_time(self):
        return parse_iso(self._dataset.get("timeline_base", "2026-06-01T00:00:00Z"))

    def demo_cases(self) -> List[Dict[str, Any]]:
        """Public catalogue of demo cases (for the /demo endpoint and UI)."""
        return [
            {
                "case_id": case["case_id"],
                "title": case.get("title", ""),
                "summary": case.get("summary", ""),
                "expected_outcome": case.get("expected_outcome", ""),
                "wallet": case["wallet"],
                "chain": case.get("chain", "ethereum"),
                "data_origin": DATA_SYNTHETIC,
            }
            for case in self._dataset.get("cases", [])
        ]

    def case_for_wallet(self, wallet: str) -> Optional[Dict[str, Any]]:
        return self._cases_by_wallet.get(wallet.lower())

    def wallet_for_case_id(self, case_id: str) -> Optional[str]:
        case = self._cases_by_id.get(str(case_id).upper())
        return case["wallet"] if case else None

    # -------------------------------------------------------- capabilities ---
    async def get_transactions(self, wallet: str, chain: str) -> ProviderResult:
        if not self.supports_chain(chain):
            return ProviderResult.not_supported(self.name, f"chain:{chain}")
        subject = wallet.lower()
        case = self.case_for_wallet(subject)
        if case is not None:
            txs = self._build_case_transactions(case, subject)
            source = f"mock_dataset:{case['case_id']}"
        elif subject in self._case_member_addresses:
            # Closed-world rule: this address is part of a curated case's declared
            # flow, so the case already contains every transaction for it.
            return ProviderResult.no_data(
                self.name,
                "mock_dataset:closed_world",
                "Address belongs to a curated demo case; its transactions are "
                "already included in that case and no extra synthetic history is "
                "generated for it.",
            )
        else:
            txs = self._build_generated_transactions(subject)
            source = "mock_generated"
        if not txs:
            return ProviderResult.no_data(
                self.name, source, "Synthetic wallet has no transaction history."
            )
        return ProviderResult.ok_result(
            data=txs,
            provider=self.name,
            source=source,
            data_origin=DATA_SYNTHETIC,
            record_count=len(txs),
            synthetic=True,
        )

    async def get_transfers(self, wallet: str, chain: str) -> ProviderResult:
        # In the normalized model transfers and transactions share one shape.
        return await self.get_transactions(wallet, chain)

    async def get_entity(self, address: str, chain: str) -> ProviderResult:
        """MockProvider deliberately does not label entities.

        Labelling comes from the local VASP registry (vasp_engine) so that the
        demo does not pretend to have a commercial intelligence database.
        """
        return ProviderResult.not_supported(self.name, "get_entity")

    async def get_risk(self, address: str, chain: str) -> ProviderResult:
        return ProviderResult.not_supported(self.name, "get_risk")

    # ------------------------------------------------------------ builders ---
    def _build_case_transactions(
        self, case: Dict[str, Any], subject: str
    ) -> List[Dict[str, Any]]:
        base = self.base_time
        rng = random.Random(f"case::{case['case_id']}")
        chain = case.get("chain", "ethereum")
        txs: List[Dict[str, Any]] = []
        counter = {"n": 0}

        def tx_hash(tag: str) -> str:
            counter["n"] += 1
            digest = hashlib.sha256(
                f"{case['case_id']}|{tag}|{counter['n']}".encode()
            ).hexdigest()
            return "0x" + digest[:64]

        # 1. Inbound funding of the suspect wallet (synthetic origin address).
        funding_source = self._dataset.get(
            "unknown_source_address", "0x1111000000000000000000000000000000000fff"
        )
        funding_total = float(case.get("funding_usd", 0) or 0)
        funding_count = int(case.get("funding_tx_count", 0) or 0)
        for index in range(funding_count):
            share = funding_total / max(funding_count, 1)
            amount_usd = round(share * rng.uniform(0.8, 1.2), 2)
            txs.append(
                {
                    "tx_hash": tx_hash("funding"),
                    "chain": chain,
                    "from_address": funding_source,
                    "to_address": subject,
                    "token": "USDT",
                    "amount": round(amount_usd, 2),
                    "amount_usd": amount_usd,
                    "timestamp": _iso(base, index * 3.0),
                    "block_number": 20_000_000 + index,
                    "note": "synthetic inbound funding",
                }
            )

        # 2. Outbound chains towards labelled destinations.
        def emit_chain(
            destination: str,
            intermediaries: List[str],
            tx_count: int,
            total_usd: float,
            token: str,
            start_offset: float,
            span: float,
            tag: str,
        ) -> None:
            hops = [subject] + [str(a).lower() for a in intermediaries] + [destination.lower()]
            per_leg_count = max(1, int(tx_count))
            for leg_index in range(len(hops) - 1):
                src, dst = hops[leg_index], hops[leg_index + 1]
                # Later legs carry slightly less value (fees / partial forwarding).
                leg_total = total_usd * (1.0 - 0.04 * leg_index)
                leg_count = max(1, per_leg_count - leg_index)
                for i in range(leg_count):
                    amount_usd = round(leg_total / leg_count, 2)
                    hours = start_offset + (span * i / max(leg_count, 1)) + leg_index * 1.5
                    txs.append(
                        {
                            "tx_hash": tx_hash(f"{tag}-{leg_index}"),
                            "chain": chain,
                            "from_address": src,
                            "to_address": dst,
                            "token": token,
                            "amount": round(amount_usd, 4),
                            "amount_usd": amount_usd,
                            "timestamp": _iso(base, hours),
                            "block_number": 20_000_100
                            + leg_index * 1000
                            + i
                            + counter["n"],
                            "note": f"synthetic {tag} leg {leg_index + 1}",
                        }
                    )

        for path in case.get("paths", []) or []:
            emit_chain(
                destination=path["target_address"],
                intermediaries=path.get("intermediaries", []) or [],
                tx_count=int(path.get("tx_count", 1)),
                total_usd=float(path.get("total_usd", 0.0)),
                token=path.get("token", "ETH"),
                start_offset=float(path.get("start_offset_hours", 24)),
                span=float(path.get("span_hours", 200)),
                tag=f"vasp-{path.get('vasp_id', 'unknown')}",
            )

        for path in case.get("risk_paths", []) or []:
            emit_chain(
                destination=path["entity_address"],
                intermediaries=path.get("intermediaries", []) or [],
                tx_count=int(path.get("tx_count", 1)),
                total_usd=float(path.get("total_usd", 0.0)),
                token=path.get("token", "ETH"),
                start_offset=float(path.get("start_offset_hours", 4)),
                span=float(path.get("span_hours", 60)),
                tag="risk",
            )

        for path in case.get("unlabelled_paths", []) or []:
            emit_chain(
                destination=path["target_address"],
                intermediaries=path.get("intermediaries", []) or [],
                tx_count=int(path.get("tx_count", 1)),
                total_usd=float(path.get("total_usd", 0.0)),
                token=path.get("token", "ETH"),
                start_offset=float(path.get("start_offset_hours", 24)),
                span=float(path.get("span_hours", 200)),
                tag="peer",
            )

        # 3. Rapid-movement demonstration: funds forwarded within minutes.
        if case.get("rapid_movement"):
            hop = "0xad09000000000000000000000000000000000409"
            for i in range(3):
                txs.append(
                    {
                        "tx_hash": tx_hash("rapid"),
                        "chain": chain,
                        "from_address": subject,
                        "to_address": hop,
                        "token": "USDT",
                        "amount": 9000,
                        "amount_usd": 9000.0,
                        "timestamp": _iso(base, 0.15 + i * 0.12),
                        "block_number": 20_000_050 + i,
                        "note": "synthetic rapid movement",
                    }
                )

        txs.sort(key=lambda t: t["timestamp"])
        return txs

    def _build_generated_transactions(self, subject: str) -> List[Dict[str, Any]]:
        """Deterministic scenario for an arbitrary (non-demo) address."""
        seed = int(hashlib.sha256(subject.encode()).hexdigest()[:12], 16)
        rng = random.Random(seed)
        base = self.base_time
        chain = "ethereum"
        txs: List[Dict[str, Any]] = []

        # ~12% of arbitrary wallets deliberately have no history so the
        # "empty wallet history" path is demonstrable.
        if seed % 100 < 12:
            return []

        def tx_hash(tag: str, i: int) -> str:
            return "0x" + hashlib.sha256(f"{subject}|{tag}|{i}".encode()).hexdigest()[:64]

        # Candidate labelled destinations from the synthetic registry.
        pools = [
            ("0xb1de0051000000000000000000000000000000d1", "USDT"),
            ("0xc0de0051000000000000000000000000000000d1", "USDC"),
            ("0xa4de005100000000000000000000000000000bd1", "ETH"),
            ("0x0cde00510000000000000000000000000000e1d1", "USDT"),
        ]
        rng.shuffle(pools)
        chosen = pools[: rng.randint(1, 3)]

        counter = 0
        funding = rng.uniform(15_000, 180_000)
        for i in range(rng.randint(2, 5)):
            counter += 1
            amount = round(funding / 4 * rng.uniform(0.6, 1.4), 2)
            txs.append(
                {
                    "tx_hash": tx_hash("fund", counter),
                    "chain": chain,
                    "from_address": "0x1111000000000000000000000000000000000fff",
                    "to_address": subject,
                    "token": "USDT",
                    "amount": amount,
                    "amount_usd": amount,
                    "timestamp": _iso(base, i * 4.0),
                    "block_number": 20_100_000 + counter,
                    "note": "synthetic generated funding",
                }
            )

        for index, (destination, token) in enumerate(chosen):
            hop_count = rng.choice([0, 1, 1, 2])
            hops = [subject]
            for h in range(hop_count):
                digest = hashlib.sha256(
                    f"{subject}|hop|{index}|{h}".encode()
                ).hexdigest()
                hops.append("0x" + digest[:40])
            hops.append(destination)
            leg_txs = rng.randint(3, 30)
            leg_value = funding * rng.uniform(0.15, 0.55)
            for leg in range(len(hops) - 1):
                for i in range(max(1, leg_txs - leg * 2)):
                    counter += 1
                    amount = round(leg_value / max(1, leg_txs), 2)
                    txs.append(
                        {
                            "tx_hash": tx_hash(f"leg{index}-{leg}", counter),
                            "chain": chain,
                            "from_address": hops[leg],
                            "to_address": hops[leg + 1],
                            "token": token,
                            "amount": amount,
                            "amount_usd": amount,
                            "timestamp": _iso(base, 20 + i * 6 + leg * 2 + index * 3),
                            "block_number": 20_200_000 + counter,
                            "note": "synthetic generated flow",
                        }
                    )

        txs.sort(key=lambda t: t["timestamp"])
        return txs
