"""Arkham Intelligence adapter - ADAPTER SKELETON ONLY.

Status: NOT CONFIGURED / NOT VERIFIED. Arkham's API access and schema are not
verified here, so no endpoint or field mapping is invented.
"""

from __future__ import annotations

from typing import Optional

from ..core.config import settings
from ..core.constants import DATA_LIVE
from .base import IntelligenceProvider, ProviderResult


class ArkhamProvider(IntelligenceProvider):
    name = "arkham"
    kind = "intelligence"
    data_origin = DATA_LIVE
    requires_api_key = True
    api_key_name = "ARKHAM_API_KEY"
    supported_chains = ("ethereum",)
    documentation = "https://www.arkhamintelligence.com/ (API access required)"

    def __init__(self, api_key: Optional[str] = None) -> None:
        super().__init__(api_key or settings.api_key("arkham"))

    async def get_entity(self, address: str, chain: str) -> ProviderResult:
        if not self.is_configured():
            return ProviderResult.not_configured(self.name, "Set ARKHAM_API_KEY in .env.")
        return ProviderResult(
            state="NOT_SUPPORTED",
            provider=self.name,
            source=self.name,
            message="Arkham adapter is a skeleton; endpoint/schema not verified.",
        )
