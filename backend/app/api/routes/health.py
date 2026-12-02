"""Health and metadata routes (FastAPI)."""

from __future__ import annotations

from fastapi import APIRouter

from ..router import get_router

router = APIRouter(tags=["health"])


@router.get("/health")
def health():
    return get_router().health()[1]


@router.get("/api/v1/health")
def health_v1():
    return get_router().health()[1]


@router.get("/api/v1/providers")
def providers():
    return get_router().providers()[1]


@router.get("/api/v1/vasps")
def vasps():
    return get_router().vasps()[1]


@router.get("/api/v1/scoring")
def scoring():
    return get_router().scoring_model()[1]


@router.get("/api/v1/contract")
def contract():
    return get_router().contract()[1]


@router.get("/api/v1/demo/cases")
def demo_cases():
    return get_router().demo_cases()[1]


@router.get("/api/v1/audit")
def audit(limit: int = 50):
    return get_router().audit_log(limit)[1]


@router.post("/api/v1/cache/clear")
def clear_cache():
    return get_router().clear_cache()[1]
