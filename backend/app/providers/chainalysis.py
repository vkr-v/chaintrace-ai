"""Chainalysis adapter - ADAPTER SKELETON ONLY.

Status: NOT CONFIGURED / NOT VERIFIED. Chainalysis APIs require a commercial
contract; no endpoint or schema is invented here.
"""

from __future__ import annotations

from typing import Optional

from ..core.config import settings
from ..core.constants import DATA_LIVE
from .base import IntelligenceProvider, ProviderResult


class ChainalysisProvider(IntelligenceProvider):
    name = "chainalysis"
    kind = "intelligence"
    data_origin = DATA_LIVE
    requires_api_key = True
    api_key_name = "CHAINALYSIS_API_KEY"
    supported_chains = ("ethereum",)
    documentation = "https://www.chainalysis.com/ (API access under contract)"

    def __init__(self, api_key: Optional[str] = None) -> None:
        super().__init__(api_key or settings.api_key("chainalysis"))

    async def get_entity(self, address: str, chain: str) -> ProviderResult:
        if not self.is_configured():
            return ProviderResult.not_configured(
                self.name, "Set CHAINALYSIS_API_KEY in .env."
            )
        return ProviderResult(
            state="NOT_SUPPORTED",
            provider=self.name,
            source=self.name,
            message="Chainalysis adapter is a skeleton; endpoint/schema not verified.",
        )
