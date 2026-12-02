"""Input validation for wallets, chains and requests."""

from __future__ import annotations

import re
from typing import Optional

from ..core.constants import KNOWN_CHAINS, SUPPORTED_CHAINS
from ..core.exceptions import (
    InvalidRequestError,
    InvalidWalletError,
    UnsupportedChainError,
)

ETH_ADDRESS_RE = re.compile(r"^0x[0-9a-fA-F]{40}$")
TX_HASH_RE = re.compile(r"^0x[0-9a-fA-F]{64}$")
CASE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_\-\.]{2,63}$")


def normalize_chain(chain: Optional[str]) -> str:
    """Normalize and validate the chain name.

    Only Ethereum is implemented in the prototype; other known chains raise
    UnsupportedChainError with an explicit message instead of pretending.
    """
    if not chain or not str(chain).strip():
        raise UnsupportedChainError("A blockchain must be specified.")
    value = str(chain).strip().lower()
    aliases = {
        "eth": "ethereum",
        "ethereum": "ethereum",
        "mainnet": "ethereum",
        "erc20": "ethereum",
        "btc": "bitcoin",
        "bitcoin": "bitcoin",
        "bsc": "bnb",
        "bnb": "bnb",
        "binance-smart-chain": "bnb",
        "trx": "tron",
        "tron": "tron",
        "sol": "solana",
        "solana": "solana",
        "matic": "polygon",
        "polygon": "polygon",
    }
    value = aliases.get(value, value)
    if value in SUPPORTED_CHAINS:
        return value
    if value in KNOWN_CHAINS:
        raise UnsupportedChainError(
            f"Chain '{value}' is recognised but NOT SUPPORTED in this prototype.",
            {"supported_chains": list(SUPPORTED_CHAINS), "requested": value},
        )
    raise UnsupportedChainError(
        f"Unknown chain '{value}'.",
        {"supported_chains": list(SUPPORTED_CHAINS)},
    )


def validate_wallet(wallet: Optional[str], chain: str) -> str:
    """Validate a wallet address for the given chain and return it lowercased."""
    if not wallet or not str(wallet).strip():
        raise InvalidWalletError("A wallet address must be provided.")
    value = str(wallet).strip()
    if chain == "ethereum":
        if ETH_ADDRESS_RE.match(value):
            return value.lower()
        raise InvalidWalletError(
            _address_hint(value),
            {
                "wallet": value,
                "length": len(value),
                "expected_format": "0x + 40 hexadecimal characters (20 bytes)",
            },
        )
    raise UnsupportedChainError(f"Validation for chain '{chain}' is not supported.")


def _address_hint(value: str) -> str:
    """Explain *why* an Ethereum address was rejected.

    The most common investigator mistake is pasting a 64-hex transaction hash
    instead of a 40-hex address, so that case is named explicitly.
    """
    base = "Invalid Ethereum address. Expected 0x followed by 40 hex characters."
    if TX_HASH_RE.match(value):
        return (
            f"{base} This value has 64 hex characters, which is a TRANSACTION HASH, "
            "not a wallet address. Look up the transaction on a block explorer and "
            "submit its 'From' or 'To' address instead."
        )
    if not value.lower().startswith("0x"):
        return f"{base} The value is missing the '0x' prefix."
    body = value[2:]
    if not all(c in "0123456789abcdefABCDEF" for c in body):
        return f"{base} The value contains non-hexadecimal characters."
    return f"{base} The value has {len(body)} hex characters instead of 40."


def validate_case_id(case_id: Optional[str]) -> str:
    if not case_id or not str(case_id).strip():
        raise InvalidRequestError("case_id is required (SAHYOG case reference).")
    value = str(case_id).strip()
    if not CASE_ID_RE.match(value):
        raise InvalidRequestError(
            "case_id must be 3-64 characters of letters, digits, '-', '_' or '.'.",
            {"case_id": value},
        )
    return value


def validate_max_hops(max_hops: Optional[int], hard_limit: int) -> int:
    if max_hops is None:
        return hard_limit
    try:
        value = int(max_hops)
    except (TypeError, ValueError):
        raise InvalidRequestError("max_hops must be an integer.")
    if value < 1:
        raise InvalidRequestError("max_hops must be at least 1.")
    return min(value, hard_limit)


def is_valid_wallet(wallet: str, chain: str = "ethereum") -> bool:
    """Non-raising helper used by the graph/registry code."""
    try:
        validate_wallet(wallet, chain)
        return True
    except Exception:
        return False
