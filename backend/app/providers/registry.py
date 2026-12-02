"""Provider registry and selection.

The rest of the application only asks for "the active data provider" and
"the active intelligence provider". Swapping providers is a configuration
change (PROVIDER=..., INTELLIGENCE_PROVIDER=...), never a code change.
"""

from __future__ import annotations

from typing import Dict, List, Optional, Type

from ..core.config import settings
from ..core.logging_config import get_logger
from .alchemy import AlchemyProvider
from .arkham import ArkhamProvider
from .base import IntelligenceProvider
from .bitquery import BitqueryProvider
from .blockscout import BlockscoutProvider
from .chainalysis import ChainalysisProvider
from .elliptic import EllipticProvider
from .etherscan import EtherscanProvider
from .goldrush import GoldRushProvider
from .mock import MockProvider
from .trm import TrmProvider

log = get_logger("providers.registry")

PROVIDER_CLASSES: Dict[str, Type[IntelligenceProvider]] = {
    "mock": MockProvider,
    "etherscan": EtherscanProvider,
    "alchemy": AlchemyProvider,
    "bitquery": BitqueryProvider,
    "blockscout": BlockscoutProvider,
    "goldrush": GoldRushProvider,
    "trm": TrmProvider,
    "arkham": ArkhamProvider,
    "elliptic": EllipticProvider,
    "chainalysis": ChainalysisProvider,
}

# Which adapters are genuinely implemented vs skeletons (documented honestly).
IMPLEMENTATION_STATUS: Dict[str, str] = {
    "mock": "implemented",
    "etherscan": "implemented",
    "alchemy": "implemented",
    "bitquery": "implemented_not_verified",
    "blockscout": "implemented",
    "goldrush": "adapter_skeleton",
    "trm": "adapter_skeleton",
    "arkham": "adapter_skeleton",
    "elliptic": "adapter_skeleton",
    "chainalysis": "adapter_skeleton",
}

#: Providers usable on a genuinely free tier (no credit card, no contract).
FREE_TIER_PROVIDERS = ("mock", "etherscan", "alchemy", "blockscout")

_instances: Dict[str, IntelligenceProvider] = {}


def get_provider(name: str) -> IntelligenceProvider:
    """Return a cached provider instance by name (falls back to mock)."""
    key = (name or "mock").lower()
    if key in _instances:
        return _instances[key]
    provider_cls = PROVIDER_CLASSES.get(key)
    if provider_cls is None:
        log.warning("Unknown provider '%s'; using MockProvider instead.", key)
        provider_cls = MockProvider
        key = "mock"
    instance = provider_cls()
    _instances[key] = instance
    return instance


def get_data_provider() -> IntelligenceProvider:
    """Active blockchain data provider, with automatic mock fallback.

    If the configured provider is not usable (missing key), the prototype falls
    back to MockProvider so a demo never fails. The fallback is always visible
    in the API response via ``provider`` and ``data_origin``.
    """
    provider = get_provider(settings.PROVIDER)
    if not provider.is_configured():
        log.warning(
            "Provider '%s' is NOT CONFIGURED - falling back to MockProvider (synthetic data).",
            provider.name,
        )
        return get_provider("mock")
    return provider


def get_intelligence_provider() -> Optional[IntelligenceProvider]:
    """Optional entity/risk enrichment provider (None when disabled)."""
    name = settings.INTELLIGENCE_PROVIDER
    if not name or name in ("none", "off", "disabled"):
        return None
    provider = get_provider(name)
    if not provider.is_configured():
        log.info("Intelligence provider '%s' is NOT CONFIGURED; skipping enrichment.", name)
        return None
    return provider


def get_mock_provider() -> MockProvider:
    provider = get_provider("mock")
    assert isinstance(provider, MockProvider)
    return provider


def provider_status_report() -> List[Dict[str, object]]:
    """Honest status for every known adapter (used by /health and docs)."""
    report: List[Dict[str, object]] = []
    active_data = get_data_provider().name
    active_intel = get_intelligence_provider()
    for name, provider_cls in PROVIDER_CLASSES.items():
        instance = get_provider(name)
        status = instance.status()
        status["implementation"] = IMPLEMENTATION_STATUS.get(name, "unknown")
        status["free_tier"] = name in FREE_TIER_PROVIDERS
        status["active"] = name == active_data or (
            active_intel is not None and active_intel.name == name
        )
        report.append(status)
    return report
