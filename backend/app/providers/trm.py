"""TRM Labs adapter - ADAPTER SKELETON ONLY.

Status: NOT CONFIGURED / NOT VERIFIED.
TRM Labs is a licensed commercial blockchain intelligence provider. Its API
endpoints and response schema are only available under contract, so no endpoint
or field mapping is invented here. When credentials become available, implement
``_call`` and map the response into the normalized Entity shape documented in
``expected_normalized_shape``.
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from ..core.config import settings
from ..core.constants import DATA_LIVE
from .base import IntelligenceProvider, ProviderResult


class TrmProvider(IntelligenceProvider):
    name = "trm"
    kind = "intelligence"
    data_origin = DATA_LIVE
    requires_api_key = True
    api_key_name = "TRM_API_KEY"
    supported_chains = ("ethereum",)
    documentation = "https://www.trmlabs.com/ (API access under contract)"

    #: Shape the adapter must produce once implemented (consumed by
    #: app/utils/normalization.py -> normalize_entity).
    expected_normalized_shape: Dict[str, Any] = {
        "address": "0x...",
        "entity_type": "vasp | mixer | sanctioned | high_risk_service | unknown",
        "name": "e.g. Binance",
        "vasp_id": "binance",
        "category": "centralized_exchange",
        "source": "trm",
        "confidence": 0.0,
        "tags": [],
    }

    def __init__(self, api_key: Optional[str] = None) -> None:
        super().__init__(api_key or settings.api_key("trm"))

    async def get_entity(self, address: str, chain: str) -> ProviderResult:
        if not self.is_configured():
            return ProviderResult.not_configured(
                self.name,
                "TRM Labs requires a commercial contract. Set TRM_API_KEY in .env.",
            )
        # Credentials present but the schema is unverified: never fabricate data.
        return ProviderResult(
            state="NOT_SUPPORTED",
            provider=self.name,
            source=self.name,
            message=(
                "TRM adapter is a skeleton. Endpoint/schema not verified; "
                "implement TrmProvider.get_entity before enabling."
            ),
        )

    async def get_risk(self, address: str, chain: str) -> ProviderResult:
        if not self.is_configured():
            return ProviderResult.not_configured(self.name)
        return ProviderResult(
            state="NOT_SUPPORTED",
            provider=self.name,
            source=self.name,
            message="TRM risk scoring not implemented in this prototype.",
        )
