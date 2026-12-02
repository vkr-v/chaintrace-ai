"""Elliptic adapter - ADAPTER SKELETON ONLY.

Status: NOT CONFIGURED / NOT VERIFIED. Elliptic requires a commercial contract;
no endpoint or schema is invented here.
"""

from __future__ import annotations

from typing import Optional

from ..core.config import settings
from ..core.constants import DATA_LIVE
from .base import IntelligenceProvider, ProviderResult


class EllipticProvider(IntelligenceProvider):
    name = "elliptic"
    kind = "intelligence"
    data_origin = DATA_LIVE
    requires_api_key = True
    api_key_name = "ELLIPTIC_API_KEY"
    supported_chains = ("ethereum",)
    documentation = "https://www.elliptic.co/ (API access under contract)"

    def __init__(self, api_key: Optional[str] = None) -> None:
        super().__init__(api_key or settings.api_key("elliptic"))

    async def get_entity(self, address: str, chain: str) -> ProviderResult:
        if not self.is_configured():
            return ProviderResult.not_configured(self.name, "Set ELLIPTIC_API_KEY in .env.")
        return ProviderResult(
            state="NOT_SUPPORTED",
            provider=self.name,
            source=self.name,
            message="Elliptic adapter is a skeleton; endpoint/schema not verified.",
        )
