"""Normalization layer.

Every provider returns loosely-typed dictionaries. This module converts them
into ChainTrace AI's normalized dataclasses. The engines only ever see these
normalized objects.
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional

from ..core.constants import DATA_SYNTHETIC, ENTITY_UNKNOWN, RETRIEVAL_PROVIDER
from ..services.valuation import VALUATION_AVAILABLE, VALUATION_UNAVAILABLE

#: Sentinel so a provider's explicit ``None`` is distinguishable from an absent key.
_MISSING = object()
from ..models.entity import Entity
from ..models.transaction import Transaction
from ..models.wallet import Wallet
from .formatting import parse_iso, safe_float, safe_int, utc_now_iso


def _first(raw: Dict[str, Any], *keys: str, default: Any = None) -> Any:
    for key in keys:
        if key in raw and raw[key] not in (None, ""):
            return raw[key]
    return default


def normalize_transaction(
    raw: Dict[str, Any],
    chain: str,
    provider: str,
    data_origin: str = DATA_SYNTHETIC,
    subject: Optional[str] = None,
    retrieval: str = RETRIEVAL_PROVIDER,
    fetched_for: Optional[str] = None,
    fetch_hop: int = 0,
    source: Optional[str] = None,
) -> Optional[Transaction]:
    """Convert one provider transaction dict into a normalized Transaction.

    Returns None when the record does not contain the minimum required fields
    (from/to). Malformed provider records are skipped rather than crashing.
    """
    from_address = _first(raw, "from_address", "from", "sender", default="")
    to_address = _first(raw, "to_address", "to", "receiver", default="")
    if not from_address or not to_address:
        return None

    tx_hash = str(_first(raw, "tx_hash", "hash", "transaction_hash", default="") or "")
    token = str(_first(raw, "token", "symbol", "asset", default="ETH") or "ETH")
    amount = safe_float(_first(raw, "amount", "value", "quantity", default=0.0))

    # Phase 3: honest USD handling. An explicit None means "no price available",
    # which must NOT collapse to 0.0 and must NOT default to the token quantity.
    # NOTE: _first() skips None values, which would make an explicit
    # "amount_usd": None look like an absent key. Check presence directly.
    raw_usd = _MISSING
    for _key in ("amount_usd", "value_usd", "usd_value"):
        if _key in raw:
            raw_usd = raw[_key]
            break
    if raw_usd is _MISSING:
        # Legacy/mock records without any USD field: the amount is the value
        # (mock data is denominated in USD by construction).
        amount_usd: Optional[float] = amount
        valuation_status = raw.get("valuation_status") or VALUATION_AVAILABLE
    elif raw_usd is None:
        amount_usd = None
        valuation_status = raw.get("valuation_status") or VALUATION_UNAVAILABLE
    else:
        amount_usd = safe_float(raw_usd)
        valuation_status = raw.get("valuation_status") or VALUATION_AVAILABLE
    timestamp = _first(raw, "timestamp", "block_timestamp", "time", default=None)
    parsed = parse_iso(timestamp)
    timestamp_iso = (
        parsed.replace(microsecond=0).isoformat().replace("+00:00", "Z")
        if parsed
        else utc_now_iso()
    )

    from_address = str(from_address).lower()
    to_address = str(to_address).lower()

    direction = None
    if subject:
        subject_l = subject.lower()
        if from_address == subject_l:
            direction = "out"
        elif to_address == subject_l:
            direction = "in"

    return Transaction(
        tx_hash=tx_hash,
        chain=chain,
        from_address=from_address,
        to_address=to_address,
        token=token,
        amount=amount,
        amount_usd=amount_usd,
        valuation_status=valuation_status,
        valuation_method=raw.get("valuation_method"),
        timestamp=timestamp_iso,
        block_number=safe_int(_first(raw, "block_number", "block", default=0)),
        provider=provider,
        data_origin=data_origin,
        direction=direction,
        retrieval=retrieval,
        fetched_for=(fetched_for or subject or "").lower() or None,
        fetch_hop=fetch_hop,
        source=source,
        metadata={
            k: v
            for k, v in raw.items()
            if k
            not in {
                "tx_hash",
                "hash",
                "transaction_hash",
                "from_address",
                "from",
                "sender",
                "to_address",
                "to",
                "receiver",
                "token",
                "symbol",
                "asset",
                "amount",
                "value",
                "quantity",
                "amount_usd",
                "value_usd",
                "usd_value",
                "timestamp",
                "block_timestamp",
                "time",
                "block_number",
                "block",
                "valuation_status",
                "valuation_method",
            }
        },
    )


def normalize_transactions(
    raws: Iterable[Dict[str, Any]],
    chain: str,
    provider: str,
    data_origin: str = DATA_SYNTHETIC,
    subject: Optional[str] = None,
    limit: Optional[int] = None,
    retrieval: str = RETRIEVAL_PROVIDER,
    fetched_for: Optional[str] = None,
    fetch_hop: int = 0,
    source: Optional[str] = None,
) -> List[Transaction]:
    result: List[Transaction] = []
    for raw in raws or []:
        if not isinstance(raw, dict):
            continue
        tx = normalize_transaction(
            raw, chain, provider, data_origin, subject,
            retrieval=retrieval, fetched_for=fetched_for,
            fetch_hop=fetch_hop, source=source,
        )
        if tx is None:
            continue
        result.append(tx)
        if limit is not None and len(result) >= limit:
            break
    result.sort(key=lambda t: t.timestamp)
    return result


def normalize_entity(
    raw: Optional[Dict[str, Any]],
    address: str,
    chain: str,
    source: str,
) -> Entity:
    """Convert a provider entity dict into a normalized Entity."""
    if not raw:
        return Entity(address=address.lower(), chain=chain, source=source)
    return Entity(
        address=str(_first(raw, "address", default=address)).lower(),
        chain=chain,
        entity_type=str(_first(raw, "entity_type", "type", default=ENTITY_UNKNOWN)),
        name=_first(raw, "name", "entity", "entity_name", default=None),
        vasp_id=_first(raw, "vasp_id", default=None),
        category=_first(raw, "category", default=None),
        source=str(_first(raw, "source", default=source)),
        confidence=safe_float(
            _first(raw, "confidence", "source_confidence", default=0.0)
        ),
        tags=list(raw.get("tags") or []),
        metadata={k: v for k, v in raw.items() if k == "notes"},
    )


def build_wallet_summary(
    address: str,
    chain: str,
    transactions: List[Transaction],
    provider: str,
    data_origin: str,
) -> Wallet:
    """Derive a normalized Wallet object from its normalized transactions."""
    subject = address.lower()
    total_in = sum(t.usd_or_zero for t in transactions if t.to_address == subject)
    total_out = sum(t.usd_or_zero for t in transactions if t.from_address == subject)
    timestamps = sorted(t.timestamp for t in transactions if t.timestamp)
    return Wallet(
        address=subject,
        chain=chain,
        first_seen=timestamps[0] if timestamps else None,
        last_seen=timestamps[-1] if timestamps else None,
        tx_count=len(transactions),
        total_in_usd=total_in,
        total_out_usd=total_out,
        provider=provider,
        data_origin=data_origin,
    )


def build_timeline(transactions: List[Transaction], limit: int = 60) -> List[Dict[str, Any]]:
    """Chronological, UI-ready transaction timeline."""
    ordered = sorted(transactions, key=lambda t: t.timestamp)
    timeline: List[Dict[str, Any]] = []
    for tx in ordered[:limit]:
        timeline.append(
            {
                "timestamp": tx.timestamp,
                "tx_hash": tx.tx_hash,
                "from_address": tx.from_address,
                "to_address": tx.to_address,
                "token": tx.token,
                "amount": tx.amount,
                "amount_usd": (
                    None if tx.amount_usd is None else round(tx.amount_usd, 2)
                ),
                "valuation_status": tx.valuation_status,
                "direction": tx.direction,
                "data_origin": tx.data_origin,
            }
        )
    return timeline
