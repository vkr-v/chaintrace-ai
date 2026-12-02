"""Investigation routes (FastAPI): the main SAHYOG endpoint."""

from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter, Body

from ..router import get_router

router = APIRouter(prefix="/api/v1/investigations", tags=["investigations"])


@router.post("/analyze")
def analyze(payload: Dict[str, Any] = Body(...)):
    """Analyse a suspect wallet and return the nearest VASP association."""
    return get_router().analyze(payload)[1]


@router.get("")
def recent(limit: int = 25):
    return get_router().recent_investigations(limit)[1]


@router.get("/{case_id}")
def get_case(case_id: str):
    return get_router().get_case(case_id)[1]
