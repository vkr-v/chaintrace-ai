#!/usr/bin/env python3
"""Build a REAL VASP registry from free public sources.

This is what makes live-mode attribution work without a commercial
intelligence contract. It writes ``backend/app/data/vasp_registry.live.json``,
which the app prefers over the synthetic registry when present (the synthetic
demo entries stay layered underneath, so the five demo cases keep working).

Sources (all free, no API key, no login):

1. **Exchange / service address labels** — brianleect/etherscan-labels on GitHub
   (MIT). A community snapshot of publicly-visible Etherscan address name tags.
   ~30k Ethereum addresses; we keep only the exchange/VASP ones.
   https://github.com/brianleect/etherscan-labels

2. **Sanctioned addresses** — the US Treasury OFAC SDN list (public domain).
   Crypto addresses appear in the SDN remarks fields; we extract Ethereum ones.
   https://www.treasury.gov/ofac/downloads/sdn.csv

Classification is delegated to ``backend/app/utils/labels.py`` so this bulk
builder and the realtime Blockscout adapter can never disagree about what counts
as Binance or as a mixer.

Honesty rules enforced here:
  * `source` and `source_confidence` reflect what the source actually is.
    Community-scraped labels get 0.75, not 0.95.
  * Deposit addresses cannot be distinguished from hot wallets in this data, so
    every address is recorded as `hot_wallet`. We do not guess a role.
  * `comprehensive` stays false. This is a partial, best-effort registry.
  * If a source is unreachable, the build reports it and continues; it never
    fabricates entries to fill a gap.

Usage:
    python3 scripts/build_registry.py
    python3 scripts/build_registry.py --out custom.json --min-addresses 1
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Tuple

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT = PROJECT_ROOT / "backend" / "app" / "data" / "vasp_registry.live.json"

# Reuse the single shared classifier instead of a second copy of the rules.
sys.path.insert(0, str(PROJECT_ROOT / "backend"))
from app.utils.labels import classify_risk, classify_vasp, coverage  # noqa: E402

LABELS_URL = (
    "https://raw.githubusercontent.com/brianleect/etherscan-labels/main/"
    "data/etherscan/combined/combinedAllLabels.json"
)
OFAC_SDN_URL = "https://www.treasury.gov/ofac/downloads/sdn.csv"

ETH_ADDRESS_RE = re.compile(r"0x[0-9a-fA-F]{40}")

#: VASP recognition is delegated to ``backend/app/utils/labels.py`` (113 services)
#: so this bulk builder and the realtime Blockscout adapter share one rule set.

#: High-risk (non-VASP) entities, matched by EXACT label slug only.
#:
#: Substring matching on the display name was tried and rejected: it pulled in
#: ~3,000 "Multichain Hack Alert" addresses, which are VICTIM addresses being
#: warned, not perpetrators. Mislabelling a victim as high-risk would corrupt
#: every risk score, so only explicit curated label slugs are trusted here.
#: Slug counts observed in the source snapshot are noted for transparency.
RISK_DEFINITIONS: Dict[str, Tuple[str, str, str, float]] = {
    # slug                  entity_id        display                              type                 confidence
    "ofac-sanctions-lists": ("ofac_labelled", "OFAC-sanctioned address (labelled)", "sanctioned",        0.90),
    "tornado-cash":         ("mixer_tornado", "Tornado Cash",                       "mixer",             0.90),
    "ethereum-mixer":       ("mixer_generic", "Mixer / tumbler service",            "mixer",             0.80),
    "blocked":              ("blocked",       "Blocked / flagged address",          "high_risk_service", 0.60),
    "fraud-proof":          ("fraud",         "Reported fraud address",             "high_risk_service", 0.60),
    "gambling":             ("gambling",      "Gambling service",                   "high_risk_service", 0.70),
}

LABEL_SOURCE = "etherscan_public_labels_community_snapshot"
LABEL_CONFIDENCE = 0.75          # community-scraped, not vendor-verified
OFAC_SOURCE = "us_treasury_ofac_sdn"
OFAC_CONFIDENCE = 0.95           # authoritative government list


def log(message: str) -> None:
    print(message, flush=True)


def fetch(url: str, timeout: float = 90.0) -> str:
    request = urllib.request.Request(
        url, headers={"User-Agent": "ChainTraceAI-registry-builder/1.0"}
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read().decode("utf-8", errors="replace")


# ------------------------------------------------------------------ sources --
def build_from_labels() -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Dict[str, Any]], str]:
    """Return (vasps, risk_entities, status)."""
    vasps: Dict[str, Dict[str, Any]] = {}
    risks: Dict[str, Dict[str, Any]] = {}
    try:
        raw = fetch(LABELS_URL)
        dataset = json.loads(raw)
    except (urllib.error.URLError, urllib.error.HTTPError, json.JSONDecodeError, OSError) as exc:
        return {}, {}, f"UNAVAILABLE ({type(exc).__name__}: {exc})"

    for address, record in dataset.items():
        if not ETH_ADDRESS_RE.fullmatch(address):
            continue
        address = address.lower()
        name = str(record.get("name") or "")
        labels = [str(label).lower() for label in (record.get("labels") or [])]

        # A risk-flavoured name disqualifies the address from VASP attribution:
        # "Binance Hacker" is an attacker, not Binance. It is NOT promoted to a
        # risk entity here either - only the curated slugs below are trusted.
        risk_flavoured = classify_risk(name, labels) is not None

        matched_vasp = None if risk_flavoured else classify_vasp(name, labels)

        if matched_vasp is not None:
            entry = vasps.setdefault(matched_vasp.vasp_id, {
                "vasp_id": matched_vasp.vasp_id,
                "name": matched_vasp.name,
                "category": matched_vasp.category,
                "jurisdiction": matched_vasp.jurisdiction,
                "source": LABEL_SOURCE,
                "source_confidence": LABEL_CONFIDENCE,
                "notes": (
                    "Addresses derived from publicly-visible Etherscan name tags "
                    "(community snapshot). Roles are unknown, so all are recorded "
                    "as hot_wallet."
                ),
                "addresses": [],
            })
            entry["addresses"].append({
                "address": address,
                "chain": "ethereum",
                "role": "hot_wallet",
                "source": LABEL_SOURCE,
                "source_confidence": LABEL_CONFIDENCE,
                "observed_label": name,
            })
            continue

        # Risk entities: EXACT label slug match only (see RISK_DEFINITIONS note).
        for slug, (entity_id, display, entity_type, confidence) in RISK_DEFINITIONS.items():
            if slug in labels:
                entry = risks.setdefault(entity_id, {
                    "entity_id": entity_id,
                    "name": display,
                    "entity_type": entity_type,
                    "category": entity_type,
                    "source": LABEL_SOURCE,
                    "source_confidence": confidence,
                    "matched_label_slug": slug,
                    "addresses": [],
                })
                entry["addresses"].append({
                    "address": address,
                    "chain": "ethereum",
                    "observed_label": name,
                })
                break

    return vasps, risks, f"OK ({len(dataset)} labelled addresses scanned)"


def build_from_ofac() -> Tuple[Dict[str, Any], str]:
    """Extract Ethereum addresses from the OFAC SDN list."""
    try:
        raw = fetch(OFAC_SDN_URL)
    except (urllib.error.URLError, urllib.error.HTTPError, OSError) as exc:
        return {}, f"UNAVAILABLE ({type(exc).__name__}: {exc})"

    addresses = sorted({match.lower() for match in ETH_ADDRESS_RE.findall(raw)})
    if not addresses:
        return {}, "OK (no Ethereum addresses found in the current SDN list)"

    entity = {
        "entity_id": "ofac_sdn",
        "name": "OFAC SDN sanctioned address",
        "entity_type": "sanctioned",
        "category": "sanctioned",
        "source": OFAC_SOURCE,
        "source_confidence": OFAC_CONFIDENCE,
        "notes": (
            "Ethereum addresses extracted from the US Treasury OFAC Specially "
            "Designated Nationals list (public domain). Authoritative for "
            "sanctions status at the time of the build."
        ),
        "addresses": [{"address": a, "chain": "ethereum"} for a in addresses],
    }
    return entity, f"OK ({len(addresses)} sanctioned Ethereum addresses)"


# -------------------------------------------------------------------- main ---
def main() -> int:
    parser = argparse.ArgumentParser(description="Build the live VASP registry.")
    parser.add_argument("--out", default=str(DEFAULT_OUT), help="output JSON path")
    parser.add_argument("--min-addresses", type=int, default=1,
                        help="drop VASPs with fewer than this many addresses")
    args = parser.parse_args()

    log("=" * 74)
    log("  ChainTrace AI - live VASP registry builder")
    log("  Sources: Etherscan public label snapshot (MIT) + OFAC SDN (public domain)")
    log("=" * 74)

    log("\n[1/2] Fetching public address labels…")
    vasps, risks, labels_status = build_from_labels()
    log(f"      {labels_status}")

    log("\n[2/2] Fetching OFAC SDN sanctions list…")
    ofac_entity, ofac_status = build_from_ofac()
    log(f"      {ofac_status}")

    if ofac_entity:
        risks["ofac_sdn"] = ofac_entity

    # Drop thin entries and de-duplicate addresses within each VASP.
    cleaned: List[Dict[str, Any]] = []
    for entry in vasps.values():
        seen = set()
        unique = []
        for address in entry["addresses"]:
            if address["address"] in seen:
                continue
            seen.add(address["address"])
            unique.append(address)
        entry["addresses"] = unique
        if len(unique) >= args.min_addresses:
            cleaned.append(entry)
    cleaned.sort(key=lambda e: -len(e["addresses"]))

    risk_list = list(risks.values())
    risk_list.sort(key=lambda e: -len(e["addresses"]))

    vasp_addresses = sum(len(e["addresses"]) for e in cleaned)
    risk_addresses = sum(len(e["addresses"]) for e in risk_list)

    if not cleaned and not risk_list:
        log("\nERROR: no data could be retrieved from any source. "
            "Registry NOT written; the app will keep using the synthetic registry.")
        return 1

    registry = {
        "registry_version": "1.0-live",
        "generated_at": datetime.now(timezone.utc)
        .replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "data_origin": "REAL_PUBLIC_SOURCES",
        "comprehensive": False,
        "disclaimer": (
            "REAL addresses compiled from FREE PUBLIC SOURCES. This registry is "
            "NOT comprehensive and is NOT a licensed commercial intelligence "
            "dataset. Exchange labels come from publicly-visible Etherscan name "
            "tags via a community snapshot (source_confidence 0.75) and may be "
            "incomplete or out of date. Sanctions data comes from the US Treasury "
            "OFAC SDN list (source_confidence 0.95). Deposit-address roles cannot "
            "be determined from these sources, so all VASP addresses are recorded "
            "as hot_wallet. An address appearing here indicates ASSOCIATION with "
            "the named service, never ownership of a customer account."
        ),
        "sources": [
            {
                "name": "Etherscan public address labels (community snapshot)",
                "url": "https://github.com/brianleect/etherscan-labels",
                "licence": "MIT",
                "status": labels_status,
                "source_confidence": LABEL_CONFIDENCE,
            },
            {
                "name": "US Treasury OFAC SDN list",
                "url": OFAC_SDN_URL,
                "licence": "public domain",
                "status": ofac_status,
                "source_confidence": OFAC_CONFIDENCE,
            },
        ],
        "statistics": {
            "vasp_count": len(cleaned),
            "vasp_addresses": vasp_addresses,
            "risk_entity_count": len(risk_list),
            "risk_addresses": risk_addresses,
            "classifier_rules": coverage(),
        },
        "vasps": cleaned,
        "risk_entities": risk_list,
    }

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(registry, indent=2), encoding="utf-8")

    log("\n" + "-" * 74)
    log(f"  VASPs written        : {len(cleaned)}  ({vasp_addresses} addresses)")
    for entry in cleaned[:15]:
        log(f"      {entry['name']:22} {len(entry['addresses']):5} addresses")
    if len(cleaned) > 15:
        log(f"      … and {len(cleaned) - 15} more")
    log(f"  Risk entities written: {len(risk_list)}  ({risk_addresses} addresses)")
    for entry in risk_list[:8]:
        log(f"      {entry['name']:22} {len(entry['addresses']):5} addresses  [{entry['entity_type']}]")
    rules = coverage()
    log(f"  Classifier rules     : {rules['distinct_vasps']} VASPs, "
        f"{rules['distinct_risk_entities']} risk entities")
    log("-" * 74)
    log(f"  Output: {out_path}")
    log("\n  The app loads this file automatically (REGISTRY=auto), layering the")
    log("  synthetic demo registry underneath so the demo cases still resolve.")
    log("  For live blockchain data and realtime labels as well:")
    log("      PROVIDER=etherscan")
    log("      ETHERSCAN_API_KEY=<free key from https://etherscan.io/myapikey>")
    log("      INTELLIGENCE_PROVIDER=blockscout      # free, no key required")
    log("-" * 74)
    return 0


if __name__ == "__main__":
    sys.exit(main())
