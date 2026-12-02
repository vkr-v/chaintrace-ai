"""GoldRush (formerly Covalent) adapter - ADAPTER SKELETON ONLY.

Status: NOT VERIFIED. The GoldRush transactions endpoint is publicly documented,
but it is not implemented here to avoid shipping an unverified integration.
Alchemy is the implemented real blockchain data provider in this prototype.
"""

from __future__ import annotations

from typing import Optional

from ..core.config import settings
from ..core.constants import DATA_LIVE
from .base import IntelligenceProvider, ProviderResult


class GoldRushProvider(IntelligenceProvider):
    name = "goldrush"
    kind = "blockchain_data"
    data_origin = DATA_LIVE
    requires_api_key = True
    api_key_name = "GOLDRUSH_API_KEY"
    supported_chains = ("ethereum",)
    documentation = "https://goldrush.dev/docs/"

    def __init__(self, api_key: Optional[str] = None) -> None:
        super().__init__(api_key or settings.api_key("goldrush"))

    async def get_transactions(self, wallet: str, chain: str) -> ProviderResult:
        if not self.is_configured():
            return ProviderResult.not_configured(self.name, "Set GOLDRUSH_API_KEY in .env.")
        return ProviderResult(
            state="NOT_SUPPORTED",
            provider=self.name,
            source=self.name,
            message="GoldRush adapter is a skeleton; not implemented in this prototype.",
        )
