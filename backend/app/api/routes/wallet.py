"""Wallet routes (FastAPI)."""

from __future__ import annotations

from fastapi import APIRouter

from ..router import get_router

router = APIRouter(prefix="/api/v1/wallet", tags=["wallet"])


@router.get("/{wallet}")
def wallet_summary(wallet: str, chain: str = "ethereum"):
    return get_router().wallet(wallet, chain)[1]
