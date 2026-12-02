"""Shared constants for ChainTrace AI."""

from __future__ import annotations

# ---------------------------------------------------------------- chains -----
CHAIN_ETHEREUM = "ethereum"

# Only Ethereum is implemented in the prototype. The others are declared so the
# ChainAdapter surface is visible, but they return NOT_SUPPORTED.
SUPPORTED_CHAINS = (CHAIN_ETHEREUM,)
FUTURE_CHAINS = ("bitcoin", "bnb", "tron", "solana", "polygon")
KNOWN_CHAINS = SUPPORTED_CHAINS + FUTURE_CHAINS

# ------------------------------------------------------ provider states -----
STATE_OK = "OK"
STATE_NO_DATA = "NO_DATA"
STATE_NOT_SUPPORTED = "NOT_SUPPORTED"
STATE_NOT_CONFIGURED = "NOT_CONFIGURED"
STATE_ERROR = "ERROR"

# ------------------------------------------------------- data labelling -----
DATA_SYNTHETIC = "DEMO_SYNTHETIC"
DATA_LIVE = "LIVE_PROVIDER"
DATA_PUBLIC_REGISTRY = "PUBLIC_REGISTRY"

#: How a record physically reached us, independent of what kind of data it is.
#: ``data_origin`` answers "is this real?"; ``retrieval`` answers "where did this
#: copy come from?". A cached live transaction is still LIVE_PROVIDER data.
RETRIEVAL_PROVIDER = "PROVIDER"
RETRIEVAL_CACHE = "CACHE"
RETRIEVAL_REGISTRY = "PUBLIC_REGISTRY"

DATA_ORIGINS = (DATA_LIVE, DATA_SYNTHETIC, DATA_PUBLIC_REGISTRY)
RETRIEVAL_MODES = (RETRIEVAL_PROVIDER, RETRIEVAL_CACHE, RETRIEVAL_REGISTRY)

# ------------------------------------------------- expansion truncation -----
TRUNCATED_NODE_LIMIT = "NODE_LIMIT"
TRUNCATED_EDGE_LIMIT = "EDGE_LIMIT"
TRUNCATED_FETCH_LIMIT = "FETCH_LIMIT"
TRUNCATED_TX_LIMIT = "TX_LIMIT"
TRUNCATED_HOP_LIMIT = "HOP_LIMIT"
TRUNCATED_TIME_LIMIT = "TIME_LIMIT"

# -------------------------------------------------------- entity types ------
ENTITY_VASP = "vasp"
ENTITY_VASP_DEPOSIT = "vasp_deposit_address"
ENTITY_MIXER = "mixer"
ENTITY_SANCTIONED = "sanctioned"
ENTITY_HIGH_RISK_SERVICE = "high_risk_service"
ENTITY_UNKNOWN = "unknown"

HIGH_RISK_ENTITY_TYPES = (ENTITY_MIXER, ENTITY_SANCTIONED, ENTITY_HIGH_RISK_SERVICE)

# ------------------------------------------------------- association -------
ASSOCIATION_DIRECT = "direct"
ASSOCIATION_INDIRECT = "indirect"

# ------------------------------------------------------- graph edges -------
EDGE_TRANSFER = "transfer"

# --------------------------------------------------------- risk signals -----
RISK_SIGNALS = (
    "high_risk_entity",
    "sanctions_exposure",
    "mixer_exposure",
    "suspicious_pattern",
    "high_risk_service",
    "rapid_movement",
)

SIGNAL_UNAVAILABLE = "UNAVAILABLE"
