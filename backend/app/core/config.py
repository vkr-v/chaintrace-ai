"""ChainTrace AI - configuration.

All tunable values live here (or in the environment) so that scoring weights,
thresholds and provider selection can be changed without touching engine code.

Reads a .env file manually (no python-dotenv dependency required).
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Dict

BACKEND_DIR = Path(__file__).resolve().parents[2]          # .../backend
PROJECT_ROOT = BACKEND_DIR.parent                          # .../chaintrace-ai
APP_DIR = BACKEND_DIR / "app"
DATA_DIR = APP_DIR / "data"
FRONTEND_DIR = PROJECT_ROOT / "frontend"
REPORTS_DIR = PROJECT_ROOT / "reports" / "generated"
RUNTIME_DATA_DIR = PROJECT_ROOT / "data"


def _load_env_file() -> None:
    """Minimal .env loader. Existing environment variables always win."""
    for candidate in (PROJECT_ROOT / ".env", BACKEND_DIR / ".env"):
        if not candidate.exists():
            continue
        for raw in candidate.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = value


_load_env_file()


def _env(key: str, default: str = "") -> str:
    return os.environ.get(key, default).strip()


def _env_float(key: str, default: float) -> float:
    try:
        return float(_env(key, str(default)))
    except ValueError:
        return default


def _env_int(key: str, default: int) -> int:
    try:
        return int(_env(key, str(default)))
    except ValueError:
        return default


class Settings:
    """Runtime settings for the ChainTrace AI prototype."""

    APP_NAME = "ChainTrace AI"
    TEAM_NAME = "CIPHER NOVA"
    PROBLEM_STATEMENT = "SIH26182"
    VERSION = "0.9.0-prototype"

    APP_ENV = _env("APP_ENV", "development")
    HOST = _env("HOST", "127.0.0.1")
    PORT = _env_int("PORT", 8000)

    # Active provider: mock | etherscan | alchemy | bitquery
    # (see providers/registry.py)
    PROVIDER = _env("PROVIDER", "mock").lower()

    # Optional entity/risk enrichment provider.
    #   blockscout -> FREE, no API key, real public labels (implemented)
    #   trm | arkham | elliptic | chainalysis -> adapter skeletons; require a
    #   commercial contract and are NOT usable without one
    #   none -> disabled
    INTELLIGENCE_PROVIDER = _env("INTELLIGENCE_PROVIDER", "none").lower()

    # Max unknown counterparties sent to the intelligence provider per analysis.
    # Protects external quota; batch-capable providers use ~1 request per 20.
    ENRICHMENT_MAX_ADDRESSES = _env_int("ENRICHMENT_MAX_ADDRESSES", 60)

    API_KEYS: Dict[str, str] = {
        "etherscan": _env("ETHERSCAN_API_KEY"),
        "bitquery": _env("BITQUERY_API_KEY"),
        "alchemy": _env("ALCHEMY_API_KEY"),
        "trm": _env("TRM_API_KEY"),
        "arkham": _env("ARKHAM_API_KEY"),
        "elliptic": _env("ELLIPTIC_API_KEY"),
        "chainalysis": _env("CHAINALYSIS_API_KEY"),
        "goldrush": _env("GOLDRUSH_API_KEY"),
    }

    # Registry selection. ``auto`` prefers vasp_registry.live.json (built by
    # scripts/build_registry.py from real public sources) and falls back to the
    # synthetic registry. Force one with REGISTRY=live | synthetic.
    REGISTRY = _env("REGISTRY", "auto").lower()

    DATABASE_URL = _env("DATABASE_URL", "sqlite:///./data/chaintrace.db")

    # ----- analysis limits (keep small for the MVP) -----
    MAX_HOPS = _env_int("MAX_HOPS", 3)
    MAX_TRANSACTIONS = _env_int("MAX_TRANSACTIONS", 400)
    PROVIDER_TIMEOUT_SECONDS = _env_float("PROVIDER_TIMEOUT_SECONDS", 20.0)

    # ----- provider retry policy (Phase 2) -----
    #: Retries are attempted ONLY for transient classes (429/5xx/timeout/network).
    #: Permanent failures (401/403) are never retried.
    PROVIDER_MAX_RETRIES = _env_int("PROVIDER_MAX_RETRIES", 2)
    PROVIDER_RETRY_BASE_DELAY = _env_float("PROVIDER_RETRY_BASE_DELAY", 0.5)
    PROVIDER_RETRY_MAX_DELAY = _env_float("PROVIDER_RETRY_MAX_DELAY", 8.0)
    #: Comma-separated provider names tried, in order, when the primary fails.
    #: Empty means "no cross-provider fallback"; mock fallback is separate.
    PROVIDER_FALLBACK_CHAIN = _env("PROVIDER_FALLBACK_CHAIN", "")
    #: When false, a failing live provider does NOT silently degrade to mock.
    FALLBACK_TO_MOCK = _env("FALLBACK_TO_MOCK", "true").lower() != "false"
    CACHE_TTL_SECONDS = _env_int("CACHE_TTL_SECONDS", 3600)
    CACHE_ENABLED = _env("CACHE_ENABLED", "true").lower() != "false"

    # ----- recursive graph expansion (Phase 1) -----
    #: Master switch. When false the engine keeps the original single-fetch
    #: behaviour (subject wallet only), which is what the demo cases rely on.
    EXPANSION_ENABLED = _env("EXPANSION_ENABLED", "true").lower() != "false"
    #: Hard ceilings. Every one of these can terminate expansion early, and the
    #: reason is always reported in the response rather than hidden.
    MAX_NODES = _env_int("MAX_NODES", 250)
    MAX_EDGES = _env_int("MAX_EDGES", 800)
    MAX_TX_PER_NODE = _env_int("MAX_TX_PER_NODE", 120)
    #: Provider calls allowed for one analysis (quota guard).
    MAX_EXPANSION_FETCHES = _env_int("MAX_EXPANSION_FETCHES", 24)
    #: Counterparties expanded per hop, highest-value first.
    MAX_EXPAND_PER_HOP = _env_int("MAX_EXPAND_PER_HOP", 8)
    #: Whole-expansion wall clock budget in seconds.
    EXPANSION_BUDGET_SECONDS = _env_float("EXPANSION_BUDGET_SECONDS", 45.0)
    #: Counterparties below this USD volume are not worth a provider call.
    EXPANSION_MIN_VOLUME_USD = _env_float("EXPANSION_MIN_VOLUME_USD", 0.0)

    # ----- USD valuation policy (Phase 3) -----
    #: When a historical price is unavailable we record amount_usd = None rather
    #: than 0.0, so "no price" can never be mistaken for "worthless".
    #: Set USE_CURRENT_PRICE_FOR_HISTORICAL=true to explicitly opt in to using a
    #: current spot price as a proxy for a historical one (clearly labelled).
    USE_CURRENT_PRICE_FOR_HISTORICAL = (
        _env("USE_CURRENT_PRICE_FOR_HISTORICAL", "true").lower() == "true"
    )

    # ----- attribution scoring weights (prototype values, NOT official) -----
    ATTRIBUTION_WEIGHTS: Dict[str, float] = {
        "directness": _env_float("W_DIRECTNESS", 0.35),
        "path_proximity": _env_float("W_PATH_PROXIMITY", 0.25),
        "entity_strength": _env_float("W_ENTITY_STRENGTH", 0.20),
        "frequency": _env_float("W_FREQUENCY", 0.10),
        "volume": _env_float("W_VOLUME", 0.10),
    }

    # Feature normalisation caps
    FREQUENCY_CAP_TX = _env_int("FREQUENCY_CAP_TX", 50)
    VOLUME_CAP_USD = _env_float("VOLUME_CAP_USD", 250_000.0)

    # Attribution strength bands (score out of 100)
    STRENGTH_BANDS = (
        (70.0, "STRONG"),
        (45.0, "MODERATE"),
        (25.0, "WEAK"),
    )
    # Below this score we refuse to name a "nearest VASP"
    MIN_ATTRIBUTION_SCORE = _env_float("MIN_ATTRIBUTION_SCORE", 25.0)

    # ----- risk scoring weights (prototype values, configurable) -----
    RISK_WEIGHTS: Dict[str, float] = {
        "high_risk_entity": _env_float("R_HIGH_RISK_ENTITY", 0.30),
        "sanctions_exposure": _env_float("R_SANCTIONS", 0.25),
        "mixer_exposure": _env_float("R_MIXER", 0.15),
        "suspicious_pattern": _env_float("R_PATTERN", 0.15),
        "high_risk_service": _env_float("R_HIGH_RISK_SERVICE", 0.10),
        "rapid_movement": _env_float("R_RAPID_MOVEMENT", 0.05),
    }
    RISK_BANDS = (
        (75.0, "CRITICAL"),
        (55.0, "HIGH"),
        (30.0, "MEDIUM"),
        (10.0, "LOW"),
    )
    RAPID_MOVEMENT_MINUTES = _env_int("RAPID_MOVEMENT_MINUTES", 60)

    # Optional LLM narrative summary (never used to decide the VASP)
    LLM_ENABLED = _env("LLM_ENABLED", "false").lower() == "true"

    DISCLAIMER = (
        "VASP association is an investigative lead based on available blockchain "
        "evidence and does not establish wallet ownership, beneficial ownership or "
        "customer identity."
    )

    @property
    def sqlite_path(self) -> Path:
        url = self.DATABASE_URL
        if url.startswith("sqlite:///"):
            raw = url[len("sqlite:///") :]
            path = Path(raw)
            if not path.is_absolute():
                path = (PROJECT_ROOT / raw).resolve()
            return path
        # Unsupported URL in the prototype -> fall back to local SQLite file.
        return (RUNTIME_DATA_DIR / "chaintrace.db").resolve()

    def api_key(self, provider: str) -> str:
        return self.API_KEYS.get(provider.lower(), "")


settings = Settings()

for _directory in (REPORTS_DIR, RUNTIME_DATA_DIR):
    _directory.mkdir(parents=True, exist_ok=True)
