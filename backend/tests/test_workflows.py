from __future__ import annotations

import hashlib
import hmac
import json
import time

from fastapi.testclient import TestClient
from moto import mock_aws
import boto3

from app.api import create_app
from app.config import MOCK_ASSET_ID, MOCK_NETWORK_ID, Settings
from app.storage import DynamoRepository

SECRET = "project-mock-secret-that-is-long-enough-123"
ADMIN = "local-admin-token-that-is-long-enough-for-tests"


def settings() -> Settings:
    return Settings("development", True, MOCK_NETWORK_ID, MOCK_ASSET_ID, "127.0.0.1", ADMIN,
                    "http://127.0.0.1:8001", "znq-mock-test", "znq-test", SECRET)


@mock_aws
def test_product_invoice_is_persisted_idempotently_and_exactly() -> None:
    resource = boto3.resource("dynamodb", region_name="us-east-1", aws_access_key_id="local", aws_secret_access_key="local")
    repo = DynamoRepository("http://127.0.0.1:8001", "znq-mock-test", resource)
    app = create_app(settings(), repo)
    body = json.dumps({"project_id":"znq-test","external_order_id":"order-1","product_id":"mock-product-60","asset_id":MOCK_ASSET_ID,"network_id":MOCK_NETWORK_ID}, separators=(",", ":")).encode()
    key, nonce, timestamp = "idempotency-key-001", "nonce-product-0001", str(int(time.time()))
    canonical = "\n".join(("POST", "/api/v1/product-invoices", hashlib.sha256(body).hexdigest(), timestamp, nonce, key, "znq-test"))
    signature = hmac.new(SECRET.encode(), canonical.encode(), hashlib.sha256).hexdigest()
    headers = {"X-ZNQ-Project":"znq-test","X-ZNQ-Timestamp":timestamp,"X-ZNQ-Nonce":nonce,"X-ZNQ-Signature":signature,"Idempotency-Key":key}
    with TestClient(app) as client:
        response = client.post("/api/v1/product-invoices", content=body, headers=headers)
    assert response.status_code == 201
    assert response.json()["amount_usd"] == "50.00"
    assert response.json()["crypto_base_units"] == "50000000"
    assert repo.table.get_item(Key={"PK":f"INVOICE#{response.json()['invoice_id']}","SK":"STATE"})["Item"]["status"] == "CREATED"


@mock_aws
def test_guest_donation_minimum_and_capability_status() -> None:
    resource = boto3.resource("dynamodb", region_name="us-east-1", aws_access_key_id="local", aws_secret_access_key="local")
    repo = DynamoRepository("http://127.0.0.1:8001", "znq-mock-test", resource)
    with TestClient(create_app(settings(), repo)) as client:
        invalid = client.post("/api/v1/donation-invoices", json={"project_id":"znq-test","amount_usd":"0.001","anonymous":True})
        assert invalid.status_code == 422
        donation = client.post("/api/v1/donation-invoices", json={"project_id":"znq-test","amount_usd":"0.01","anonymous":True})
        assert donation.status_code == 201
        result = donation.json()
        assert result["type"] == "DONATION"
        assert result["amount_usd"] == "0.01"
        assert client.get(f"/api/v1/invoices/{result['invoice_id']}/status", headers={"Authorization":f"Bearer {result['checkout_capability']}"}).status_code == 200
        assert client.get(f"/api/v1/invoices/{result['invoice_id']}/status", headers={"Authorization":"Bearer invalid"}).status_code == 404


@mock_aws
def test_customer_rechecks_are_limited_to_three_and_do_not_change_payment() -> None:
    resource = boto3.resource("dynamodb", region_name="us-east-1", aws_access_key_id="local", aws_secret_access_key="local")
    repo = DynamoRepository("http://127.0.0.1:8001", "znq-mock-test", resource)
    with TestClient(create_app(settings(), repo)) as client:
        donation = client.post("/api/v1/donation-invoices", json={"project_id":"znq-test","amount_usd":"1.00","anonymous":True}).json()
        url = f"/api/v1/invoices/{donation['invoice_id']}/recheck"
        headers = {"Authorization":f"Bearer {donation['checkout_capability']}"}
        for expected in (2, 1, 0):
            response = client.post(url, headers=headers)
            assert response.status_code == 200
            assert response.json()["customer_rechecks_remaining"] == expected
            assert response.json()["status"] == "CREATED"
        assert client.post(url, headers=headers).status_code == 429
