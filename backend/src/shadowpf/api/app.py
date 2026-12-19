"""The HTTP API (``/api/v1``) and its security middleware."""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text

from shadowpf import __version__
from shadowpf.core.settings import AuthMode, Environment, Settings, get_settings
from shadowpf.db.session import owner_session
from shadowpf.services import insights

from .routers import admin, compliance, dev, general, ops, portfolios, review

log = logging.getLogger("shadowpf.api")


def _security_headers(settings: Settings) -> dict[str, str]:
    h = {
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "DENY",
        "Referrer-Policy": "no-referrer",
        "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=()",
        "Cross-Origin-Opener-Policy": "same-origin",
        "Cross-Origin-Resource-Policy": "same-origin",
        # The API serves JSON only; nothing it returns should ever be rendered as a page.
        "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'",
        "Cache-Control": "no-store",
    }
    if settings.environment is Environment.PRODUCTION:
        h["Strict-Transport-Security"] = "max-age=63072000; includeSubDomains"
    return h


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    docs = settings.environment is not Environment.PRODUCTION
    app = FastAPI(
        title="Shadow Portfolio API",
        version=__version__,
        docs_url="/api/docs" if docs else None,
        redoc_url=None,
        openapi_url="/api/openapi.json" if docs else None,
    )
    headers = _security_headers(settings)

    @app.middleware("http")
    async def harden(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        rid = request.headers.get("x-request-id") or uuid.uuid4().hex
        rid = rid[:64]
        t0 = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:  # never leak a stack trace to the client
            log.exception("unhandled error rid=%s %s %s", rid, request.method, request.url.path)
            response = JSONResponse({"detail": "Something went wrong. Reference: " + rid}, status_code=500)
        for k, v in headers.items():
            response.headers.setdefault(k, v)
        response.headers["X-Request-ID"] = rid
        log.info(
            "%s %s %s %.0fms actor=%s rid=%s",
            request.method,
            request.url.path,
            response.status_code,
            (time.perf_counter() - t0) * 1000,
            getattr(request.state, "actor", "-"),
            rid,
        )
        return response

    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origins,
            allow_credentials=False,  # bearer tokens, no cookies
            allow_methods=["GET", "POST", "PATCH", "DELETE"],
            allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
            max_age=600,
        )

    @app.get("/healthz", include_in_schema=False)
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/readyz", include_in_schema=False)
    def readyz() -> Response:
        try:
            with owner_session() as s:
                s.execute(text("SELECT 1"))
        except Exception:
            return JSONResponse({"status": "database unavailable"}, status_code=503)
        return JSONResponse({"status": "ready"})

    @app.get("/api/v1/config", tags=["general"])
    def public_config() -> dict[str, Any]:
        """What the web app needs before sign-in: how to sign in."""
        return {
            "auth_mode": settings.auth_mode.value,
            "oidc": None
            if settings.auth_mode is AuthMode.DEV
            else {
                "issuer": settings.oidc_issuer,
                "client_id": settings.oidc_client_id,
                "audience": settings.oidc_audience,
            },
            "version": __version__,
            "environment": settings.environment.value,
            "idle_timeout_minutes": settings.idle_timeout_minutes,
            "brand": settings.brand,
            "ai_insights": insights.is_enabled(insights.ai_config(settings)),
        }

    for r in (general.router, portfolios.router, review.router, compliance.router, admin.router, ops.router):
        app.include_router(r, prefix="/api/v1")
    if settings.auth_mode is AuthMode.DEV:
        if settings.environment is Environment.PRODUCTION:  # pragma: no cover - Settings already refuses this
            raise RuntimeError("dev sign-in in production")
        app.include_router(dev.router, prefix="/api/v1")
    return app
