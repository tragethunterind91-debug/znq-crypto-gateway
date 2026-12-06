from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from typing import Annotated

from fastapi import APIRouter, Cookie, Depends, FastAPI, Header, HTTPException, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware

from .config import Settings, settings_from_environment
from .contracts import (
    AdminSessionRequest,
    AdminSessionResponse,
    DonationInvoiceRequest,
    HealthResponse,
    InvoiceCreatedResponse,
    InvoiceStatusResponse,
    ProductInvoiceRequest,
)
from .money import MoneyError
from .pricing import MockZnqPricingService, PricingError
from .storage import ConditionalConflict, DynamoRepository, IdempotencyConflict

COOKIE_NAME = "znq_dev_admin"
SESSION_MAX_AGE_SECONDS = 3600
PROJECT_SIGNATURE_WINDOW_SECONDS = 300


def create_app(settings: Settings | None = None, repository: DynamoRepository | None = None) -> FastAPI:
    active_settings = settings or settings_from_environment()
    repo = repository or DynamoRepository(
        endpoint_url=active_settings.dynamodb_endpoint_url,
        table_name=active_settings.dynamodb_table_name,
    )
    pricing = MockZnqPricingService()
    app = FastAPI(title="ZNQ Crypto Payment Gateway — Mock Development", version="0.2.0")
    app.state.settings = active_settings
    app.state.repository = repo
    app.state.admin_sessions = {}
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://127.0.0.1:5173", "http://localhost:5173"],
        allow_credentials=True,
        allow_methods=["GET", "POST", "DELETE"],
        allow_headers=["Content-Type", "Authorization", "X-ZNQ-Project", "X-ZNQ-Timestamp", "X-ZNQ-Nonce", "X-ZNQ-Signature", "Idempotency-Key"],
    )
    router = APIRouter(prefix="/api/v1")

    @router.get("/health", response_model=HealthResponse)
    def health() -> HealthResponse:
        return HealthResponse(status="ok", mode="mock-development")

    @router.post("/admin/session", response_model=AdminSessionResponse)
    def create_admin_session(request: AdminSessionRequest, response: Response) -> AdminSessionResponse:
        if not hmac.compare_digest(request.dev_token, active_settings.dev_admin_token):
            raise HTTPException(status_code=401, detail="Invalid development credential")
        session_id = secrets.token_urlsafe(32)
        app.state.admin_sessions[hashlib.sha256(session_id.encode()).hexdigest()] = time.time() + SESSION_MAX_AGE_SECONDS
        response.set_cookie(
            key=COOKIE_NAME, value=session_id, max_age=SESSION_MAX_AGE_SECONDS,
            httponly=True, secure=False, samesite="strict", path="/api/v1/admin",
        )
        return AdminSessionResponse(authenticated=True, role="SUPER_ADMIN", environment="development")

    def require_local_admin(session_cookie: Annotated[str | None, Cookie(alias=COOKIE_NAME)] = None) -> AdminSessionResponse:
        if session_cookie is None:
            raise HTTPException(status_code=401, detail="Admin authentication required")
        key = hashlib.sha256(session_cookie.encode()).hexdigest()
        expiry = app.state.admin_sessions.get(key)
        if expiry is None or expiry <= time.time():
            app.state.admin_sessions.pop(key, None)
            raise HTTPException(status_code=401, detail="Admin authentication required")
        return AdminSessionResponse(authenticated=True, role="SUPER_ADMIN", environment="development")

    @router.get("/admin/session", response_model=AdminSessionResponse)
    def read_admin_session(admin: Annotated[AdminSessionResponse, Depends(require_local_admin)]) -> AdminSessionResponse:
        return admin

    @router.delete("/admin/session", status_code=204)
    def delete_admin_session(response: Response, session_cookie: Annotated[str | None, Cookie(alias=COOKIE_NAME)] = None) -> Response:
        if session_cookie:
            app.state.admin_sessions.pop(hashlib.sha256(session_cookie.encode()).hexdigest(), None)
        response.delete_cookie(key=COOKIE_NAME, path="/api/v1/admin", httponly=True, samesite="strict")
        return response

    def authenticate_project(
        request: Request,
        raw_body: bytes,
        project: str,
        timestamp: str,
        nonce: str,
        signature: str,
        idempotency_key: str,
    ) -> None:
        if project != active_settings.project_id:
            raise HTTPException(status_code=401, detail="Invalid project credentials")
        try:
            request_time = int(timestamp)
        except ValueError as exc:
            raise HTTPException(status_code=401, detail="Invalid project credentials") from exc
        if abs(int(time.time()) - request_time) > PROJECT_SIGNATURE_WINDOW_SECONDS:
            raise HTTPException(status_code=401, detail="Invalid project credentials")
        if not (16 <= len(nonce) <= 128) or not (8 <= len(idempotency_key) <= 128):
            raise HTTPException(status_code=400, detail="Invalid request metadata")
        body_digest = hashlib.sha256(raw_body).hexdigest()
        canonical = "\n".join((request.method, request.url.path, body_digest, timestamp, nonce, idempotency_key, project))
        expected = hmac.new(active_settings.project_hmac_secret.encode(), canonical.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(signature, expected):
            raise HTTPException(status_code=401, detail="Invalid project credentials")
        try:
            repo.claim_nonce(project, nonce, request_time + PROJECT_SIGNATURE_WINDOW_SECONDS)
        except ConditionalConflict as exc:
            raise HTTPException(status_code=409, detail="Request nonce has already been used") from exc

    @router.post("/product-invoices", response_model=InvoiceCreatedResponse, status_code=201)
    async def create_product_invoice(
        request: Request,
        project: Annotated[str, Header(alias="X-ZNQ-Project")],
        timestamp: Annotated[str, Header(alias="X-ZNQ-Timestamp")],
        nonce: Annotated[str, Header(alias="X-ZNQ-Nonce")],
        signature: Annotated[str, Header(alias="X-ZNQ-Signature")],
        idempotency_key: Annotated[str, Header(alias="Idempotency-Key")],
    ) -> InvoiceCreatedResponse:
        raw = await request.body()
        authenticate_project(request, raw, project, timestamp, nonce, signature, idempotency_key)
        try:
            payload = ProductInvoiceRequest.model_validate_json(raw)
            if payload.project_id != active_settings.project_id:
                raise HTTPException(status_code=403, detail="Project scope mismatch")
            quote = pricing.quote(payload.product_id)
            result = repo.create_product_invoice(payload, quote, idempotency_key, hashlib.sha256(raw).hexdigest())
            return InvoiceCreatedResponse(**result)
        except PricingError as exc:
            raise HTTPException(status_code=422, detail="Product is not available in the mock pricing catalog") from exc
        except MoneyError as exc:
            raise HTTPException(status_code=422, detail="Invalid financial amount") from exc
        except IdempotencyConflict as exc:
            raise HTTPException(status_code=409, detail="Idempotency key conflicts with a prior request") from exc
        except ConditionalConflict as exc:
            raise HTTPException(status_code=409, detail="Order reference already exists") from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="Invalid invoice request") from exc

    @router.post("/donation-invoices", response_model=InvoiceCreatedResponse, status_code=201)
    def create_donation_invoice(payload: DonationInvoiceRequest) -> InvoiceCreatedResponse:
        try:
            result = repo.create_donation_invoice(payload)
            return InvoiceCreatedResponse(**result)
        except MoneyError as exc:
            raise HTTPException(status_code=422, detail="Donation amount or precision is invalid") from exc

    @router.get("/invoices/{invoice_id}/status", response_model=InvoiceStatusResponse)
    def invoice_status(
        invoice_id: str,
        authorization: Annotated[str | None, Header()] = None,
    ) -> InvoiceStatusResponse:
        capability = authorization.removeprefix("Bearer ") if authorization and authorization.startswith("Bearer ") else ""
        try:
            result = repo.get_invoice_status(invoice_id, capability)
        except PermissionError as exc:
            raise HTTPException(status_code=404, detail="Invoice not found") from exc
        return InvoiceStatusResponse(**result)

    @router.post("/invoices/{invoice_id}/recheck", response_model=InvoiceStatusResponse)
    def recheck_invoice(
        invoice_id: str,
        authorization: Annotated[str | None, Header()] = None,
    ) -> InvoiceStatusResponse:
        capability = authorization.removeprefix("Bearer ") if authorization and authorization.startswith("Bearer ") else ""
        try:
            result = repo.customer_recheck(invoice_id, capability)
        except PermissionError as exc:
            raise HTTPException(status_code=404, detail="Invoice not found") from exc
        except ConditionalConflict as exc:
            raise HTTPException(status_code=429, detail="Customer recheck limit reached") from exc
        return InvoiceStatusResponse(**result)

    app.include_router(router)
    return app
