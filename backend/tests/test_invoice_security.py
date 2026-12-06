from __future__ import annotations

import hashlib
import hmac
import json
import time
from concurrent.futures import ThreadPoolExecutor

import boto3
import pytest
from fastapi.testclient import TestClient
from moto import mock_aws

from app.api import create_app
from app.config import MOCK_ASSET_ID, MOCK_NETWORK_ID, Settings
from app.storage import ConditionalConflict, DynamoRepository

SECRET = "project-mock-secret-that-is-long-enough-123"
ADMIN = "local-admin-token-that-is-long-enough-for-tests"
PROJECT = "znq-test"


def settings() -> Settings:
    return Settings("development", True, MOCK_NETWORK_ID, MOCK_ASSET_ID, "127.0.0.1", ADMIN,
                    "http://127.0.0.1:8001", "znq-mock-test", PROJECT, SECRET, (PROJECT, "znq-other"))


def repository(table: str = "znq-mock-test") -> DynamoRepository:
    resource = boto3.resource("dynamodb", region_name="us-east-1", aws_access_key_id="local", aws_secret_access_key="local")
    return DynamoRepository("http://127.0.0.1:8001", table, resource, (PROJECT, "znq-other"))


def product_body(order: str = "order-1") -> bytes:
    return json.dumps({"project_id":PROJECT,"external_order_id":order,"product_id":"mock-product-60","asset_id":MOCK_ASSET_ID,"network_id":MOCK_NETWORK_ID}, separators=(",", ":")).encode()


def signed_headers(body: bytes, key: str, nonce: str) -> dict[str, str]:
    timestamp = str(int(time.time()))
    canonical = "\n".join(("POST", "/api/v1/product-invoices", hashlib.sha256(body).hexdigest(), timestamp, nonce, key, PROJECT))
    signature = hmac.new(SECRET.encode(), canonical.encode(), hashlib.sha256).hexdigest()
    return {"X-ZNQ-Project":PROJECT,"X-ZNQ-Timestamp":timestamp,"X-ZNQ-Nonce":nonce,"X-ZNQ-Signature":signature,"Idempotency-Key":key}


@mock_aws
def test_product_retry_returns_original_invoice_and_rotates_capability() -> None:
    repo = repository()
    with TestClient(create_app(settings(), repo)) as client:
        body = product_body()
        first = client.post("/api/v1/product-invoices", content=body, headers=signed_headers(body,"idem-product-001","nonce-product-0001"))
        retry = client.post("/api/v1/product-invoices", content=body, headers=signed_headers(body,"idem-product-001","nonce-product-0002"))
        assert first.status_code == retry.status_code == 201
        assert first.json()["invoice_id"] == retry.json()["invoice_id"]
        assert first.json()["checkout_capability"] != retry.json()["checkout_capability"]
        assert "checkout_capability" not in str(repo.table.get_item(Key={"PK":repo._idem_pk(PROJECT,"idem-product-001"),"SK":"RESULT"})["Item"])
        assert client.get(f"/api/v1/invoices/{first.json()['invoice_id']}/status",headers={"Authorization":f"Bearer {first.json()['checkout_capability']}"}).status_code == 404
        assert client.get(f"/api/v1/invoices/{retry.json()['invoice_id']}/status",headers={"Authorization":f"Bearer {retry.json()['checkout_capability']}"}).status_code == 200


@mock_aws
def test_concurrent_product_requests_create_one_invoice() -> None:
    repo = repository()
    app = create_app(settings(),repo)
    body = product_body("concurrent-order")
    def send(index: int):
        with TestClient(app) as client:
            return client.post("/api/v1/product-invoices",content=body,headers=signed_headers(body,"idem-product-race","nonce-product-race-000"+str(index)))
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(send,(1,2)))
    assert [r.status_code for r in responses] == [201,201]
    assert responses[0].json()["invoice_id"] == responses[1].json()["invoice_id"]


@mock_aws
def test_product_idempotency_digest_conflict_and_nonce_replay() -> None:
    repo = repository()
    with TestClient(create_app(settings(),repo)) as client:
        body = product_body("digest-order")
        headers = signed_headers(body,"idem-product-digest","nonce-product-digest-0001")
        assert client.post("/api/v1/product-invoices",content=body,headers=headers).status_code == 201
        changed = product_body("different-order")
        assert client.post("/api/v1/product-invoices",content=changed,headers=signed_headers(changed,"idem-product-digest","nonce-product-digest-0002")).status_code == 409
        replay = client.post("/api/v1/product-invoices",content=body,headers=headers)
        assert replay.status_code == 201
        different_key = signed_headers(body,"idem-product-other","nonce-product-digest-0001")
        assert client.post("/api/v1/product-invoices",content=body,headers=different_key).status_code == 409


@mock_aws
def test_concurrent_duplicate_donations_are_persistent_and_idempotent() -> None:
    repo = repository()
    payload = {"project_id":PROJECT,"amount_usd":"2.50","anonymous":True}
    app = create_app(settings(),repo)
    def send(_index: int):
        with TestClient(app) as client:
            return client.post("/api/v1/donation-invoices",json=payload,headers={"Idempotency-Key":"donation-idem-0001"})
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(send,(1,2)))
    assert [r.status_code for r in responses] == [201,201]
    assert responses[0].json()["invoice_id"] == responses[1].json()["invoice_id"]
    assert responses[0].json()["checkout_capability"] != responses[1].json()["checkout_capability"]
    assert "checkout_capability" not in str(repo.table.get_item(Key={"PK":repo._idem_pk(PROJECT,"donation-idem-0001"),"SK":"RESULT"})["Item"])


@mock_aws
def test_donation_idempotency_conflict_and_unauthorized_project() -> None:
    repo = repository()
    app = create_app(settings(),repo)
    with TestClient(app) as client:
        first = client.post("/api/v1/donation-invoices",json={"project_id":PROJECT,"amount_usd":"1.00","anonymous":True},headers={"Idempotency-Key":"donation-conflict-01"})
        changed = client.post("/api/v1/donation-invoices",json={"project_id":PROJECT,"amount_usd":"3.00","anonymous":True},headers={"Idempotency-Key":"donation-conflict-01"})
        unauthorized = client.post("/api/v1/donation-invoices",json={"project_id":"not-znq","amount_usd":"1.00","anonymous":True},headers={"Idempotency-Key":"donation-unauth-01"})
    assert first.status_code == 201
    assert changed.status_code == 409
    assert unauthorized.status_code == 403


@mock_aws
def test_capability_expiry_and_invoice_id_guessing(monkeypatch: pytest.MonkeyPatch) -> None:
    repo = repository()
    app = create_app(settings(),repo)
    with TestClient(app) as client:
        donation = client.post("/api/v1/donation-invoices",json={"project_id":PROJECT,"amount_usd":"0.01"},headers={"Idempotency-Key":"capability-expiry-01"}).json()
        guessed = client.get("/api/v1/invoices/inv_guessed/status",headers={"Authorization":"Bearer anything"})
        assert guessed.status_code == 404
        monkeypatch.setattr("app.storage.time.time",lambda: donation["capability_expires_at"]+1)
        expired = client.get(f"/api/v1/invoices/{donation['invoice_id']}/status",headers={"Authorization":f"Bearer {donation['checkout_capability']}"})
        assert expired.status_code == 404


@mock_aws
def test_mock_address_claim_is_unique_and_retired_addresses_cannot_be_reused(monkeypatch: pytest.MonkeyPatch) -> None:
    repo = repository()
    monkeypatch.setattr(repo,"_mock_address",lambda _invoice_id:"MOCK_ONLY_SHARED_ADDRESS")
    first = repo.create_donation_invoice(__import__("app.contracts",fromlist=["DonationInvoiceRequest"]).DonationInvoiceRequest(project_id=PROJECT,amount_usd="1.00"),"address-claim-001")
    with pytest.raises(ConditionalConflict):
        repo.create_donation_invoice(__import__("app.contracts",fromlist=["DonationInvoiceRequest"]).DonationInvoiceRequest(project_id=PROJECT,amount_usd="1.00"),"address-claim-002")
    repo.retire_address(first["mock_address"],first["invoice_id"])
    with pytest.raises(ConditionalConflict):
        repo.create_donation_invoice(__import__("app.contracts",fromlist=["DonationInvoiceRequest"]).DonationInvoiceRequest(project_id=PROJECT,amount_usd="1.00"),"address-claim-003")


@mock_aws
def test_failed_database_transaction_leaves_no_partial_invoice(monkeypatch: pytest.MonkeyPatch) -> None:
    repo = repository()
    original = repo.client.transact_write_items
    def fail_once(**kwargs):
        raise RuntimeError("simulated local database failure")
    monkeypatch.setattr(repo.client,"transact_write_items",fail_once)
    from app.contracts import DonationInvoiceRequest
    with pytest.raises(RuntimeError):
        repo.create_donation_invoice(DonationInvoiceRequest(project_id=PROJECT,amount_usd="1.00"),"failure-recovery-01")
    assert repo.table.scan().get("Items",[]) == []
    monkeypatch.setattr(repo.client,"transact_write_items",original)
    recovered = repo.create_donation_invoice(DonationInvoiceRequest(project_id=PROJECT,amount_usd="1.00"),"failure-recovery-01")
    assert recovered["invoice_id"]
