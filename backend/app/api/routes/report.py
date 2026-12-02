"""Report routes (FastAPI)."""

from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Body
from fastapi.responses import HTMLResponse, Response

from ..router import get_router

router = APIRouter(prefix="/api/v1/reports", tags=["reports"])


@router.post("/{case_id}")
def generate_report(case_id: str, payload: Optional[Dict[str, Any]] = Body(default=None)):
    return get_router().report(case_id, payload)[1]


@router.get("/{case_id}/html", response_class=HTMLResponse)
def report_html(case_id: str):
    _, html_text = get_router().report_html_raw(case_id)
    return HTMLResponse(content=html_text)


@router.get("/{case_id}/pdf")
def report_pdf(case_id: str):
    """Download the investigation report as a PDF."""
    _, pdf_bytes = get_router().report_pdf_raw(case_id)
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{case_id}_chaintrace_report.pdf"'
        },
    )
