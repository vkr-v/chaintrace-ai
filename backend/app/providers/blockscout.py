"""Blockscout adapter - FREE, keyless entity intelligence.

This is the only genuinely free entity-labelling source we found that resolves
plain externally-owned accounts (exchange hot wallets), not just contracts. It
is what makes realtime VASP attribution possible without a commercial
Chainalysis / TRM / Elliptic contract.

Endpoint (public, no key, no login, verified 2026-08-27):

    GET https://metadata.services.blockscout.com/api/v1/metadata
        ?addresses=<comma separated>&chainId=1

Response shape actually observed:

    {"addresses": {"0x28C6...d60": {"tags": [
        {"slug": "binance-hot-wallet", "name": "Binance: Hot Wallet",
         "tagType": "name", "meta": "{\\"main_entity\\":\\"Binance\\"}"},
        {"slug": "exchange", "name": "Exchange", "tagType": "generic", ...},
        {"slug": "ofac-sanctions-lists", "name": "OFAC Sanctions Lists", ...}
    ]}}}

Honesty rules enforced here:
  * A tag is only turned into an entity when ``app/utils/labels.py`` recognises
    it by an explicit rule. Unrecognised tags are returned as raw
    ``observed_tags`` metadata and the address stays UNKNOWN - we never guess a
    VASP from an unfamiliar label.
  * Risk tags beat VASP tags: "Binance Hacker" is an attacker, not Binance.
  * ``source_confidence`` is 0.80 for tags carried by this aggregator and 0.95
    when the tag is an OFAC sanctions listing, which is authoritative. It is
    never the ~0.99 a licensed vendor dataset would justify.
  * Deposit-address roles are not published here, so every VASP address is
    recorded as ``hot_wallet``. We do not invent a role.
"""

from __future__ import annotations

import asyncio
import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional

from ..core.config import settings
from ..core.constants import DATA_LIVE, ENTITY_SANCTIONED, ENTITY_VASP
from ..core.logging_config import get_logger
from ..utils.labels import classify
from .base import IntelligenceProvider, ProviderResult

log = get_logger("providers.blockscout")

METADATA_URL = "https://metadata.services.blockscout.com/api/v1/metadata"
CHAIN_IDS = {"ethereum": "1"}

#: Confidence in a label carried by this aggregator (not vendor-verified).
TAG_CONFIDENCE = 0.80
#: Confidence in an OFAC sanctions listing surfaced through it (authoritative).
SANCTIONS_CONFIDENCE = 0.95

SANCTIONS_SLUGS = ("ofac-sanctions-lists", "sanctioned", "sanctions")

#: Batch size for the metadata endpoint. Kept modest to stay polite.
BATCH_SIZE = 20


class BlockscoutProvider(IntelligenceProvider):
    name = "blockscout"
    kind = "intelligence"
    data_origin = DATA_LIVE
    requires_api_key = False
    api_key_name = ""

    supports_pagination = False
    supports_token_transfers = False
    supports_native_transfers = False
    supports_usd_pricing = False
    supports_block_timestamps = False
    supports_recursive_expansion = False
    rate_limit_note = "public endpoint; be conservative"
    max_records_per_request = 20          # batch entity lookup
    supported_chains = ("ethereum",)
    documentation = (
        "https://docs.blockscout.com/ - public metadata service, no API key required"
    )

    def __init__(self, api_key: Optional[str] = None) -> None:
        super().__init__(api_key)
        #: address -> normalized entity dict (or None when unlabelled).
        self._cache: Dict[str, Optional[Dict[str, Any]]] = {}

    # ------------------------------------------------------------ transport --
    def _fetch(self, addresses: List[str], chain_id: str) -> Dict[str, Any]:
        """Blocking batch GET. Raises RuntimeError with a readable message."""
        query = urllib.parse.urlencode(
            {"addresses": ",".join(addresses), "chainId": chain_id}
        )
        request = urllib.request.Request(
            f"{METADATA_URL}?{query}",
            headers={"User-Agent": "ChainTraceAI/prototype"},
            method="GET",
        )
        try:
            with urllib.request.urlopen(
                request, timeout=settings.PROVIDER_TIMEOUT_SECONDS
            ) as response:
                raw = response.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            raise RuntimeError(f"HTTP {exc.code} from Blockscout metadata service") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"Network error contacting Blockscout: {exc.reason}") from exc
        except Exception as exc:
            raise RuntimeError(f"Unexpected error contacting Blockscout: {exc}") from exc
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise RuntimeError("Invalid JSON from Blockscout metadata service.") from exc
        return payload.get("addresses") or {}

    # -------------------------------------------------------------- shaping --
    @staticmethod
    def _tag_meta(tag: Dict[str, Any]) -> Dict[str, Any]:
        """``meta`` arrives as a JSON *string*; decode defensively."""
        meta = tag.get("meta")
        if isinstance(meta, dict):
            return meta
        if isinstance(meta, str) and meta.strip():
            try:
                decoded = json.loads(meta)
                return decoded if isinstance(decoded, dict) else {}
            except json.JSONDecodeError:
                return {}
        return {}

    def _shape(self, address: str, record: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Turn a metadata record into a normalize_entity-ready dict, or None."""
        tags = [t for t in (record.get("tags") or []) if isinstance(t, dict)]
        if not tags:
            return None

        observed = [
            {
                "slug": str(t.get("slug") or ""),
                "name": str(t.get("name") or ""),
                "type": str(t.get("tagType") or ""),
            }
            for t in tags
        ]
        slugs = {o["slug"].lower() for o in observed}
        names = [o["name"] for o in observed]
        entities = [
            str(self._tag_meta(t).get("main_entity") or "").strip()
            for t in tags
        ]
        entities = [e for e in entities if e]

        # Every candidate string the classifier may match against.
        candidates = names + entities + [o["slug"] for o in observed]

        # Risk tags outrank VASP tags: "Binance Hacker" is an attacker, not
        # Binance, so every candidate is classified before deciding.
        vasp_verdict = None
        risk_verdict = None
        for candidate in candidates:
            verdict = classify(candidate)
            if verdict is None:
                continue
            if verdict[0] == "risk" and risk_verdict is None:
                risk_verdict = verdict
            elif verdict[0] == "vasp" and vasp_verdict is None:
                vasp_verdict = verdict
        verdict = risk_verdict or vasp_verdict

        sanctioned = bool(slugs.intersection(SANCTIONS_SLUGS))

        base: Dict[str, Any] = {
            "address": address.lower(),
            "source": self.name,
            "tags": ["hot_wallet"],
            "observed_tags": observed,
        }

        if sanctioned:
            # An OFAC listing is the strongest and most actionable fact here and
            # outranks any exchange label on the same address.
            base.update(
                {
                    "entity_type": ENTITY_SANCTIONED,
                    "name": names[0] if names else "OFAC-listed address",
                    "category": "sanctioned",
                    "confidence": SANCTIONS_CONFIDENCE,
                    "tags": ["risk_entity", "ofac_sanctions_list"],
                }
            )
            return base

        if verdict is None:
            return None

        kind, definition = verdict
        if kind == "vasp":
            base.update(
                {
                    "entity_type": ENTITY_VASP,
                    "name": definition.name,
                    "vasp_id": definition.vasp_id,
                    "category": definition.category,
                    "confidence": TAG_CONFIDENCE,
                }
            )
        else:
            base.update(
                {
                    "entity_type": definition.entity_type,
                    "name": definition.name,
                    "category": definition.category,
                    "confidence": TAG_CONFIDENCE,
                    "tags": ["risk_entity"],
                }
            )
        return base

    # ---------------------------------------------------------- capabilities -
    async def get_entity(self, address: str, chain: str) -> ProviderResult:
        results = await self.get_entities([address], chain)
        if not results.ok:
            return results
        data = results.data or {}
        record = data.get(address.lower())
        if not record:
            return ProviderResult.no_data(
                self.name,
                "blockscout_metadata",
                "No recognised public label for this address.",
            )
        return ProviderResult.ok_result(
            data=record,
            provider=self.name,
            source="blockscout_metadata",
            data_origin=DATA_LIVE,
            **{"label_confidence": record.get("confidence")},
        )

    async def get_entities(self, addresses: List[str], chain: str) -> ProviderResult:
        """Batch lookup: address -> normalized entity dict (labelled only).

        ``VaspEngine`` prefers this over ``get_entity`` because one HTTP request
        can resolve 20 counterparties.
        """
        chain_id = CHAIN_IDS.get(chain)
        if chain_id is None:
            return ProviderResult.not_supported(self.name, f"chain:{chain}")

        wanted = [a.lower() for a in addresses if a]
        pending = [a for a in dict.fromkeys(wanted) if a not in self._cache]

        errors: List[str] = []
        for start in range(0, len(pending), BATCH_SIZE):
            batch = pending[start : start + BATCH_SIZE]
            try:
                records = await asyncio.to_thread(self._fetch, batch, chain_id)
            except RuntimeError as exc:
                errors.append(str(exc))
                continue
            # Responses are keyed by checksummed address; normalize to lowercase.
            lowered = {
                str(key).lower(): value
                for key, value in records.items()
                if isinstance(value, dict)
            }
            for address in batch:
                record = lowered.get(address)
                self._cache[address] = (
                    self._shape(address, record) if record else None
                )

        if errors and all(a not in self._cache for a in wanted):
            message = "; ".join(errors)
            log.warning("Blockscout metadata lookup failed: %s", message)
            return ProviderResult.error(self.name, message)

        labelled = {
            address: self._cache[address]
            for address in wanted
            if self._cache.get(address)
        }
        meta: Dict[str, Any] = {
            "requested": len(wanted),
            "labelled": len(labelled),
            "tier": "free_keyless",
        }
        if errors:
            meta["partial_errors"] = errors
        return ProviderResult.ok_result(
            data=labelled,
            provider=self.name,
            source="blockscout_metadata",
            data_origin=DATA_LIVE,
            **meta,
        )
