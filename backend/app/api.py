from __future__ import annotations

import hmac
from typing import Annotated

from fastapi import APIRouter, Cookie, Depends, FastAPI, HTTPException, Response, status
from fastapi.middleware.cors import CORSMiddleware

from .config import Settings, settings_from_environment
from .contracts import AdminSessionRequest, AdminSessionResponse, HealthResponse

COOKIE_NAME = "znq_dev_admin"
SESSION_MAX_AGE_SECONDS = 3600


def create_app(settings: Settings | None = None) -> FastAPI:
    active_settings = settings or settings_from_environment()
    app = FastAPI(title="ZNQ Crypto Payment Gateway — Development Foundation", version="0.1.0")
    app.state.settings = active_settings

    # CORS is restricted to the local Vite origin. The local frontend also uses a proxy.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://127.0.0.1:5173", "http://localhost:5173"],
        allow_credentials=True,
        allow_methods=["GET", "POST", "DELETE"],
        allow_headers=["Content-Type"],
    )

    router = APIRouter(prefix="/api/v1")

    @router.get("/health", response_model=HealthResponse)
    def health() -> HealthResponse:
        return HealthResponse(status="ok", mode="mock-development")

    @router.post("/admin/session", response_model=AdminSessionResponse)
    def create_admin_session(
        request: AdminSessionRequest,
        response: Response,
    ) -> AdminSessionResponse:
        if not hmac.compare_digest(request.dev_token, active_settings.dev_admin_token):
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid development credential")
        response.set_cookie(
            key=COOKIE_NAME,
            value=active_settings.dev_admin_token,
            max_age=SESSION_MAX_AGE_SECONDS,
            httponly=True,
            secure=False,  # Permitted only because configuration enforces loopback development.
            samesite="strict",
            path="/api/v1/admin",
        )
        return AdminSessionResponse(authenticated=True, role="SUPER_ADMIN", environment="development")

    def require_local_admin(
        session_cookie: Annotated[str | None, Cookie(alias=COOKIE_NAME)] = None,
    ) -> AdminSessionResponse:
        if session_cookie is None or not hmac.compare_digest(session_cookie, active_settings.dev_admin_token):
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Admin authentication required")
        return AdminSessionResponse(authenticated=True, role="SUPER_ADMIN", environment="development")

    @router.get("/admin/session", response_model=AdminSessionResponse)
    def read_admin_session(
        admin: Annotated[AdminSessionResponse, Depends(require_local_admin)],
    ) -> AdminSessionResponse:
        return admin

    @router.delete("/admin/session", status_code=status.HTTP_204_NO_CONTENT)
    def delete_admin_session(response: Response) -> Response:
        response.delete_cookie(key=COOKIE_NAME, path="/api/v1/admin", httponly=True, samesite="strict")
        return response

    app.include_router(router)
    return app
