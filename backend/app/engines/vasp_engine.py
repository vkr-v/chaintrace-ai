"""VASP / entity registry engine.

Loads the local VASP registry plus risk-entity list and resolves addresses to
normalized ``Entity`` objects. Optionally enriches labels from a configured
intelligence provider - but never invents a label.

Two registry files can be present:

``vasp_registry.live.json``
    REAL addresses compiled from free public sources by
    ``scripts/build_registry.py``. Preferred when it exists, because it is what
    makes attribution work against live blockchain data.

``vasp_registry.json``
    The SYNTHETIC demo registry. Its addresses back the five deterministic demo
    cases, so it is layered *underneath* the live registry rather than replaced:
    a demo can be shown even while live mode is configured.

Layering rules (deliberately conservative):
  * A real label always wins; a synthetic entry never overwrites one.
  * Each address keeps its own ``source`` and ``source_confidence``, so the
    scoring engine cannot confuse a 0.9-confidence synthetic demo label with a
    0.75-confidence community-scraped real one.
  * ``comprehensive`` stays ``false`` in every case.

The registry is intentionally NOT comprehensive; that limitation is documented
in the README and returned in API metadata.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from ..core.config import DATA_DIR, settings
from ..core.constants import (
    ENTITY_HIGH_RISK_SERVICE,
    ENTITY_UNKNOWN,
    ENTITY_VASP,
    ENTITY_VASP_DEPOSIT,
    HIGH_RISK_ENTITY_TYPES,
)
from ..core.logging_config import get_logger
from ..models.entity import Entity
from ..models.vasp import Vasp, VaspAddress
from ..providers.base import IntelligenceProvider
from ..utils.formatting import safe_float
from ..utils.normalization import normalize_entity

log = get_logger("engines.vasp")

SYNTHETIC_REGISTRY_PATH = DATA_DIR / "vasp_registry.json"
LIVE_REGISTRY_PATH = DATA_DIR / "vasp_registry.live.json"

# Backwards-compatible alias used by older imports/tests.
REGISTRY_PATH = SYNTHETIC_REGISTRY_PATH

ORIGIN_REAL = "REAL_PUBLIC_SOURCES"
ORIGIN_SYNTHETIC = "DEMO_SYNTHETIC"


def select_registry_paths() -> List[Path]:
    """Registry files to load, highest precedence first.

    REGISTRY=synthetic -> synthetic only (original prototype behaviour)
    REGISTRY=live      -> live only, no synthetic labels at all (demo cases will
                          not resolve); falls back to synthetic if the file is
                          missing, with an error in the log
    REGISTRY=auto      -> live (when present) layered over the synthetic demo
                          registry, so live attribution and the five demo cases
                          both work. Real labels always win.
    """
    mode = settings.REGISTRY
    if mode == "synthetic":
        return [SYNTHETIC_REGISTRY_PATH]
    if mode == "live":
        if LIVE_REGISTRY_PATH.exists():
            return [LIVE_REGISTRY_PATH]
        log.error(
            "REGISTRY=live but %s is missing; using the synthetic registry. "
            "Build it with: python3 scripts/build_registry.py",
            LIVE_REGISTRY_PATH,
        )
        return [SYNTHETIC_REGISTRY_PATH]
    if LIVE_REGISTRY_PATH.exists():
        return [LIVE_REGISTRY_PATH, SYNTHETIC_REGISTRY_PATH]
    return [SYNTHETIC_REGISTRY_PATH]


class VaspEngine:
    """Address -> entity resolution and VASP metadata lookup."""

    def __init__(self, registry_path: Optional[Path] = None) -> None:
        if registry_path is not None:
            self._paths = [Path(registry_path)]
        else:
            self._paths = select_registry_paths()
        # Primary registry: the one whose metadata describes this run.
        self._path = self._paths[0]
        self._raw: Dict[str, Any] = self._load(self._path)

        self.vasps: Dict[str, Vasp] = {}
        self._address_index: Dict[str, Entity] = {}
        #: Per-file load report, surfaced through ``registry_summary()``.
        self._loaded: List[Dict[str, Any]] = []

        self._index(self._raw, self._path, primary=True)
        for path in self._paths[1:]:
            self._index(self._load(path), path, primary=False)

        log.info(
            "VASP registry loaded (%s): %d VASPs, %d indexed addresses [%s]",
            " + ".join(entry["file"] for entry in self._loaded),
            len(self.vasps),
            len(self._address_index),
            self.data_origin,
        )

    # -------------------------------------------------------------- metadata --
    @property
    def is_live_registry(self) -> bool:
        """True when at least one REAL address source was loaded."""
        return any(entry["data_origin"] == ORIGIN_REAL for entry in self._loaded)

    @property
    def data_origin(self) -> str:
        origins = {entry["data_origin"] for entry in self._loaded}
        if origins == {ORIGIN_REAL}:
            return ORIGIN_REAL
        if ORIGIN_REAL in origins:
            return "REAL_PUBLIC_SOURCES+DEMO_SYNTHETIC"
        return ORIGIN_SYNTHETIC

    # ---------------------------------------------------------------- load ---
    @staticmethod
    def _load(path: Path) -> Dict[str, Any]:
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            log.error("VASP registry not found at %s", path)
            return {"vasps": [], "risk_entities": []}
        except json.JSONDecodeError as exc:
            log.error("VASP registry %s is invalid JSON: %s", path.name, exc)
            return {"vasps": [], "risk_entities": []}

    def _index(self, raw: Dict[str, Any], path: Path, primary: bool) -> None:
        """Index one registry file.

        ``primary=False`` entries never overwrite an address that is already
        indexed, so a real label always beats a synthetic one.
        """
        origin = str(raw.get("data_origin", ORIGIN_SYNTHETIC))
        added = 0
        skipped = 0

        for raw_vasp in raw.get("vasps", []) or []:
            if not raw_vasp.get("vasp_id"):
                continue
            addresses = [
                VaspAddress(
                    address=str(a["address"]).lower(),
                    chain=str(a.get("chain", "ethereum")).lower(),
                    role=a.get("role", "hot_wallet"),
                    source=a.get("source", "local_registry"),
                    source_confidence=safe_float(a.get("source_confidence"), 0.5),
                )
                for a in raw_vasp.get("addresses", []) or []
                if a.get("address")
            ]
            vasp = self._upsert_vasp(raw_vasp, addresses, primary)

            for address in addresses:
                if address.address in self._address_index and not primary:
                    skipped += 1
                    continue
                is_deposit = address.role == "deposit_address"
                entity_type = ENTITY_VASP_DEPOSIT if is_deposit else ENTITY_VASP
                if vasp.category == "high_risk_service":
                    entity_type = ENTITY_HIGH_RISK_SERVICE
                label = f"{vasp.name} deposit address" if is_deposit else vasp.name
                self._address_index[address.address] = Entity(
                    address=address.address,
                    chain=address.chain,
                    entity_type=entity_type,
                    name=label,
                    vasp_id=vasp.vasp_id,
                    category=vasp.category,
                    source=address.source,
                    confidence=address.source_confidence,
                    tags=[address.role],
                    metadata={
                        "vasp_name": vasp.name,
                        "role": address.role,
                        "data_origin": origin,
                    },
                )
                added += 1

        for raw_entity in raw.get("risk_entities", []) or []:
            for a in raw_entity.get("addresses", []) or []:
                address = str(a.get("address", "")).lower()
                if not address:
                    continue
                if address in self._address_index and not primary:
                    skipped += 1
                    continue
                self._address_index[address] = Entity(
                    address=address,
                    chain=str(a.get("chain", "ethereum")).lower(),
                    entity_type=str(raw_entity.get("entity_type", ENTITY_UNKNOWN)),
                    name=raw_entity.get("name"),
                    vasp_id=None,
                    category=raw_entity.get("category"),
                    source=raw_entity.get("source", "local_registry"),
                    confidence=safe_float(raw_entity.get("source_confidence"), 0.5),
                    tags=["risk_entity"],
                    metadata={
                        "entity_id": raw_entity.get("entity_id"),
                        "data_origin": origin,
                    },
                )
                added += 1

        self._loaded.append(
            {
                "file": path.name,
                "role": "primary" if primary else "overlay",
                "registry_version": raw.get("registry_version", "unknown"),
                "data_origin": origin,
                "generated_at": raw.get("generated_at"),
                "indexed_addresses": added,
                "shadowed_addresses": skipped,
                "disclaimer": raw.get("disclaimer", ""),
                "sources": raw.get("sources", []),
            }
        )

    def _upsert_vasp(
        self, raw_vasp: Dict[str, Any], addresses: List[VaspAddress], primary: bool
    ) -> Vasp:
        """Create or extend a VASP entry.

        The same exchange can appear in both registries (e.g. ``binance``). The
        primary file defines the metadata; an overlay may only contribute
        addresses that the primary does not already have.
        """
        vasp_id = str(raw_vasp["vasp_id"])
        existing = self.vasps.get(vasp_id)
        if existing is not None:
            known = {a.address for a in existing.addresses}
            existing.addresses.extend(a for a in addresses if a.address not in known)
            return existing

        vasp = Vasp(
            vasp_id=vasp_id,
            name=str(raw_vasp.get("name", vasp_id)),
            category=raw_vasp.get("category", "centralized_exchange"),
            jurisdiction=raw_vasp.get("jurisdiction", "UNKNOWN"),
            source=raw_vasp.get("source", "local_registry"),
            source_confidence=safe_float(raw_vasp.get("source_confidence"), 0.5),
            addresses=list(addresses),
            notes=raw_vasp.get("notes", ""),
        )
        self.vasps[vasp_id] = vasp
        return vasp

    # ------------------------------------------------------------- lookups ---
    def lookup(self, address: str, chain: str = "ethereum") -> Optional[Entity]:
        entity = self._address_index.get((address or "").lower())
        if entity is None:
            return None
        if entity.chain != chain:
            return None
        return entity

    def get_vasp(self, vasp_id: str) -> Optional[Vasp]:
        return self.vasps.get(vasp_id)

    def vasp_name(self, vasp_id: str) -> str:
        vasp = self.vasps.get(vasp_id)
        return vasp.name if vasp else vasp_id

    def registry_summary(self) -> Dict[str, Any]:
        primary = self._loaded[0] if self._loaded else {}
        disclaimers = [e["disclaimer"] for e in self._loaded if e.get("disclaimer")]
        sources: List[Any] = []
        for entry in self._loaded:
            sources.extend(entry.get("sources") or [])
        return {
            "registry_version": primary.get("registry_version", "unknown"),
            "registry_file": self._path.name,
            "registry_files": [
                {
                    "file": e["file"],
                    "role": e["role"],
                    "data_origin": e["data_origin"],
                    "registry_version": e["registry_version"],
                    "generated_at": e["generated_at"],
                    "indexed_addresses": e["indexed_addresses"],
                    "shadowed_addresses": e["shadowed_addresses"],
                }
                for e in self._loaded
            ],
            "data_origin": self.data_origin,
            "is_live": self.is_live_registry,
            "generated_at": primary.get("generated_at"),
            "vasp_count": len(self.vasps),
            "indexed_addresses": len(self._address_index),
            "comprehensive": False,
            "disclaimer": " ".join(disclaimers),
            "sources": sources,
            "vasps": [
                {
                    "vasp_id": v.vasp_id,
                    "name": v.name,
                    "category": v.category,
                    "jurisdiction": v.jurisdiction,
                    "address_count": len(v.addresses),
                    "source": v.source,
                    "source_confidence": v.source_confidence,
                }
                for v in self.vasps.values()
            ],
        }

    # ---------------------------------------------------------- resolution ---
    async def resolve_entities(
        self,
        addresses: Iterable[str],
        chain: str,
        intelligence_provider: Optional[IntelligenceProvider] = None,
        subject: Optional[str] = None,
    ) -> Dict[str, Entity]:
        """Resolve a set of addresses to entities.

        Local registry first. If an intelligence provider is configured, unknown
        addresses may be enriched; failures are ignored (never fatal, never
        fabricated).
        """
        resolved: Dict[str, Entity] = {}
        unknown: List[str] = []
        for raw_address in addresses:
            address = (raw_address or "").lower()
            if not address:
                continue
            entity = self.lookup(address, chain)
            if entity is not None:
                resolved[address] = entity
            elif address != (subject or "").lower():
                unknown.append(address)

        if intelligence_provider is None or not unknown:
            return resolved

        # Enrichment is capped to protect external API quota.
        capped = unknown[: settings.ENRICHMENT_MAX_ADDRESSES]

        # Providers that support batch lookup (e.g. Blockscout) resolve up to 20
        # counterparties per HTTP request, which is what makes realtime
        # enrichment fast enough to sit in the request path.
        batch = getattr(intelligence_provider, "get_entities", None)
        if callable(batch):
            try:
                result = await batch(capped, chain)
            except Exception as exc:  # pragma: no cover - defensive
                log.warning("Batch entity enrichment failed: %s", exc)
                return resolved
            if not result.ok or not isinstance(result.data, dict):
                return resolved
            for address, payload in result.data.items():
                if not isinstance(payload, dict):
                    continue
                entity = normalize_entity(payload, address, chain, result.provider)
                if entity.is_labelled:
                    resolved[address.lower()] = entity
                    self._register_discovered(entity)
            log.info(
                "Intelligence enrichment (%s): %d/%d unknown addresses labelled.",
                result.provider,
                len(result.data),
                len(capped),
            )
            return resolved

        for address in capped:
            try:
                result = await intelligence_provider.get_entity(address, chain)
            except Exception as exc:  # pragma: no cover - defensive
                log.warning("Entity enrichment failed for %s: %s", address, exc)
                continue
            if not result.ok or not result.data:
                continue
            payload = result.data
            if isinstance(payload, list):
                payload = payload[0] if payload else None
            if not isinstance(payload, dict):
                continue
            entity = normalize_entity(payload, address, chain, result.provider)
            if entity.is_labelled:
                resolved[address] = entity
                self._register_discovered(entity)
        return resolved

    def _register_discovered(self, entity: Entity) -> None:
        """Make a provider-discovered VASP resolvable by ``get_vasp``.

        The attribution service looks up ``vasp_id`` to name a candidate. A VASP
        found live by an intelligence provider is not in the registry file, so it
        is registered in-memory with the provider as its source. Nothing is
        written back to disk: the registry file only ever contains what the
        builder script sourced.
        """
        if not entity.vasp_id or entity.vasp_id in self.vasps:
            return
        self.vasps[entity.vasp_id] = Vasp(
            vasp_id=entity.vasp_id,
            name=entity.name or entity.vasp_id,
            category=entity.category or "centralized_exchange",
            jurisdiction="UNKNOWN",
            source=entity.source,
            source_confidence=entity.confidence,
            addresses=[
                VaspAddress(
                    address=entity.address,
                    chain=entity.chain,
                    role="hot_wallet",
                    source=entity.source,
                    source_confidence=entity.confidence,
                )
            ],
            notes=(
                "Discovered at request time by the active intelligence provider; "
                "not present in the local registry file."
            ),
        )

    # ------------------------------------------------------------ risk help --
    def risk_entities_in(self, entities: Dict[str, Entity]) -> List[Entity]:
        return [e for e in entities.values() if e.entity_type in HIGH_RISK_ENTITY_TYPES]
