from fastapi.testclient import TestClient

from app.api import create_app
from app.config import settings_from_mapping
from test_config import valid_environment

ADMIN_TOKEN = "local-only-test-token-that-is-long-enough"


def client() -> TestClient:
    settings = settings_from_mapping(valid_environment())
    return TestClient(create_app(settings))


def test_admin_session_fails_without_authentication() -> None:
    with client() as test_client:
        response = test_client.get("/api/v1/admin/session")
    assert response.status_code == 401


def test_local_admin_can_authenticate_and_logout() -> None:
    with client() as test_client:
        login = test_client.post("/api/v1/admin/session", json={"dev_token": ADMIN_TOKEN})
        assert login.status_code == 200
        assert login.json() == {
            "authenticated": True,
            "role": "SUPER_ADMIN",
            "environment": "development",
        }
        assert "httponly" in login.headers.get("set-cookie", "").lower()

        session = test_client.get("/api/v1/admin/session")
        assert session.status_code == 200
        assert session.json()["authenticated"] is True

        logout = test_client.delete("/api/v1/admin/session")
        assert logout.status_code == 204
        after_logout = test_client.get("/api/v1/admin/session")
        assert after_logout.status_code == 401


def test_invalid_admin_credential_is_rejected() -> None:
    with client() as test_client:
        response = test_client.post(
            "/api/v1/admin/session",
            json={"dev_token": "wrong-local-only-test-token-that-is-long-enough"},
        )
    assert response.status_code == 401


def test_customer_account_or_payment_routes_are_not_exposed() -> None:
    with client() as test_client:
        customer_login = test_client.post("/api/v1/customer/session", json={})
        payment_route = test_client.post("/api/v1/product-invoices", json={})
    assert customer_login.status_code == 404
    assert payment_route.status_code == 404
