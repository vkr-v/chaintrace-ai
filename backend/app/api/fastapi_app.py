"""FastAPI application factory (used when FastAPI is installed).

The API contract is identical to the stdlib server in backend/main.py because
both delegate to app/api/router.py.
"""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse

from ..core.config import FRONTEND_DIR, settings
from ..core.exceptions import ChainTraceError
from ..core.logging_config import setup_logging
from ..db import database
from ..schemas.responses import error_response
from .router import error_payload, get_router
from .routes import health, investigation, report, wallet


def create_app() -> FastAPI:
    setup_logging()
    database.init_db()

    app = FastAPI(
        title=f"{settings.APP_NAME} API",
        description=(
            "Automated Attribution of Unknown Cryptocurrency Wallets to Nearest VASPs "
            "through Blockchain Intelligence APIs (SIH26182, Team CIPHER NOVA).\n\n"
            "**Association is not ownership.** Every result is an investigative lead."
        ),
        version=settings.VERSION,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],  # prototype/demo only - restrict before deployment
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(health.router)
    app.include_router(investigation.router)
    app.include_router(wallet.router)
    app.include_router(report.router)

    @app.exception_handler(ChainTraceError)
    async def chaintrace_error_handler(_request: Request, exc: ChainTraceError):
        status, payload = error_payload(exc)
        return JSONResponse(status_code=status, content=payload)

    @app.exception_handler(Exception)
    async def unhandled_error_handler(_request: Request, exc: Exception):
        status, payload = error_payload(exc)
        return JSONResponse(status_code=status, content=payload)

    @app.get("/", include_in_schema=False)
    def dashboard():
        index = FRONTEND_DIR / "index.html"
        if index.exists():
            return FileResponse(str(index))
        return JSONResponse(
            content=error_response("NOT_FOUND", "Frontend index.html not found."),
            status_code=404,
        )

    @app.get("/app.js", include_in_schema=False)
    def app_js():
        path = FRONTEND_DIR / "app.js"
        if path.exists():
            return FileResponse(str(path), media_type="application/javascript")
        return JSONResponse(content=error_response("NOT_FOUND", "app.js not found."), status_code=404)

    @app.get("/styles.css", include_in_schema=False)
    def styles_css():
        path = FRONTEND_DIR / "styles.css"
        if path.exists():
            return FileResponse(str(path), media_type="text/css")
        return JSONResponse(content=error_response("NOT_FOUND", "styles.css not found."), status_code=404)

    # Ensure the router (and its singletons) are constructed at startup.
    get_router()
    return app


app = create_app()
