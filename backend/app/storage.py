from __future__ import annotations

import hashlib
import secrets
import time
import uuid
from decimal import Decimal
from typing import Any

import boto3
from boto3.dynamodb.types import TypeSerializer
from botocore.exceptions import ClientError

from .config import MOCK_ASSET_DECIMALS, MOCK_ASSET_ID, MOCK_INVOICE_EXPIRY_SECONDS, MOCK_NETWORK_ID, MOCK_USD_RATE
from .contracts import DonationInvoiceRequest, ProductInvoiceRequest
from .money import calculate_exact_mock_crypto, parse_amount
from .pricing import ProductQuote


class ConditionalConflict(Exception):
    pass


class IdempotencyConflict(Exception):
    pass


class DynamoRepository:
    """Single-table DynamoDB repository. Financial events are app-enforced append-only."""

    def __init__(self, endpoint_url: str, table_name: str, dynamodb_resource: Any | None = None) -> None:
        self.resource = dynamodb_resource or boto3.resource(
            "dynamodb", endpoint_url=endpoint_url, region_name="us-east-1",
            aws_access_key_id="local", aws_secret_access_key="local",
        )
        self.table_name = table_name
        self.table = self.resource.Table(table_name)
        self.client = self.resource.meta.client
        self._serializer = TypeSerializer()
        try:
            self.table.load()
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") != "ResourceNotFoundException":
                raise
            self.resource.create_table(
                TableName=table_name,
                KeySchema=[{"AttributeName": "PK", "KeyType": "HASH"}, {"AttributeName": "SK", "KeyType": "RANGE"}],
                AttributeDefinitions=[{"AttributeName": "PK", "AttributeType": "S"}, {"AttributeName": "SK", "AttributeType": "S"}],
                BillingMode="PAY_PER_REQUEST",
            ).wait_until_exists()

    @staticmethod
    def _item(pk: str, sk: str, **fields: Any) -> dict[str, Any]:
        return {"PK": pk, "SK": sk, **fields}

    def _put_action(self, item: dict[str, Any]) -> dict[str, Any]:
        return {"Put": {"TableName": self.table_name, "Item": {k: self._serializer.serialize(v) for k, v in item.items()}, "ConditionExpression": "attribute_not_exists(PK)"}}

    def _transact(self, actions: list[dict[str, Any]]) -> None:
        self.client.transact_write_items(TransactItems=actions)

    def claim_nonce(self, project_id: str, nonce: str, expires_at: int) -> None:
        try:
            self.table.put_item(Item=self._item(f"NONCE#{project_id}#{nonce}", "CLAIM", expires_at=expires_at), ConditionExpression="attribute_not_exists(PK)")
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                raise ConditionalConflict from exc
            raise

    def _idempotent_result(self, scope: str, key: str, digest: str) -> dict[str, Any] | None:
        record = self.table.get_item(Key={"PK": f"IDEMPOTENCY#{scope}#{hashlib.sha256(key.encode()).hexdigest()}", "SK": "RESULT"}, ConsistentRead=True).get("Item")
        if record is None:
            return None
        if record.get("request_digest") != digest:
            raise IdempotencyConflict
        return record["response"]

    def create_product_invoice(self, payload: ProductInvoiceRequest, quote: ProductQuote, idempotency_key: str, request_digest: str) -> dict[str, Any]:
        scope = payload.project_id
        prior = self._idempotent_result(scope, idempotency_key, request_digest)
        if prior is not None:
            return prior
        final_usd, _ = parse_amount(quote.final_payable_usd, 2)
        crypto, base_units = calculate_exact_mock_crypto(final_usd)
        now = int(time.time())
        invoice_id, order_id = f"inv_{uuid.uuid4().hex}", f"ord_{uuid.uuid4().hex}"
        capability = secrets.token_urlsafe(32)
        response = {
            "invoice_id": invoice_id, "entity_id": order_id, "type": "PRODUCT",
            "project_id": payload.project_id, "amount_usd": final_usd,
            "asset_id": MOCK_ASSET_ID, "network_id": MOCK_NETWORK_ID,
            "crypto_amount": crypto, "crypto_base_units": str(base_units),
            "status": "CREATED", "created_at": now,
            "expires_at": now + MOCK_INVOICE_EXPIRY_SECONDS,
            "checkout_capability": capability,
        }
        invoice_item = self._item(
            f"INVOICE#{invoice_id}", "STATE", invoice_id=invoice_id, entity_type="PRODUCT", entity_id=order_id,
            project_id=payload.project_id, amount_usd=final_usd, asset_id=MOCK_ASSET_ID, network_id=MOCK_NETWORK_ID,
            crypto_amount=crypto, crypto_base_units=base_units, status="CREATED", status_version=1,
            created_at=now, expires_at=now + MOCK_INVOICE_EXPIRY_SECONDS,
            checkout_capability_hash=hashlib.sha256(capability.encode()).hexdigest(), customer_rechecks=0,
            observation_state="NONE", finality_state="UNKNOWN", reconciliation_state="PENDING",
            receipt_eligibility="BLOCKED", fulfilment_eligibility="BLOCKED",
        )
        order = self._item(f"ORDER#{order_id}", "SNAPSHOT", order_id=order_id, external_order_id=payload.external_order_id,
            project_id=payload.project_id, user_id=payload.user_id or "", product_id=payload.product_id,
            original_price_usd=quote.original_price_usd, discount_usd=quote.discount_usd,
            offer_id=quote.offer_id or "", final_payable_usd=final_usd, created_at=now)
        quote_item = self._item(f"QUOTE#{invoice_id}", "SNAPSHOT", source=quote.source, version=quote.version,
            rate=MOCK_USD_RATE, quoted_at=now, expires_at=now + MOCK_INVOICE_EXPIRY_SECONDS,
            amount_usd=final_usd, asset_id=MOCK_ASSET_ID, network_id=MOCK_NETWORK_ID,
            crypto_base_units=base_units, asset_decimals=MOCK_ASSET_DECIMALS)
        event = self._item(f"INVOICE#{invoice_id}", f"EVENT#{now:010d}#created", event_type="INVOICE_CREATED", status="CREATED", at=now)
        idem_pk = f"IDEMPOTENCY#{scope}#{hashlib.sha256(idempotency_key.encode()).hexdigest()}"
        idem = self._item(idem_pk, "RESULT", request_digest=request_digest, response=response)
        external_claim = self._item(f"EXTERNALORDER#{scope}#{payload.external_order_id}", "CLAIM", order_id=order_id, invoice_id=invoice_id)
        try:
            self._transact([self._put_action(order), self._put_action(invoice_item), self._put_action(quote_item), self._put_action(event), self._put_action(idem), self._put_action(external_claim)])
        except ClientError as exc:
            prior = self._idempotent_result(scope, idempotency_key, request_digest)
            if prior is not None:
                return prior
            if exc.response.get("Error", {}).get("Code") == "TransactionCanceledException":
                raise ConditionalConflict from exc
            raise
        return response

    def create_donation_invoice(self, payload: DonationInvoiceRequest) -> dict[str, Any]:
        amount_usd, _ = parse_amount(payload.amount_usd, 2)
        if Decimal(amount_usd) < Decimal("0.01"):
            raise ValueError("Donation is below the minimum")
        crypto, base_units = calculate_exact_mock_crypto(amount_usd)
        now = int(time.time())
        donation_id, invoice_id = f"don_{uuid.uuid4().hex}", f"inv_{uuid.uuid4().hex}"
        capability = secrets.token_urlsafe(32)
        response = {
            "invoice_id": invoice_id, "entity_id": donation_id, "type": "DONATION",
            "project_id": payload.project_id, "amount_usd": amount_usd,
            "asset_id": MOCK_ASSET_ID, "network_id": MOCK_NETWORK_ID,
            "crypto_amount": crypto, "crypto_base_units": str(base_units),
            "status": "CREATED", "created_at": now, "expires_at": now + MOCK_INVOICE_EXPIRY_SECONDS,
            "checkout_capability": capability,
        }
        donation = self._item(f"DONATION#{donation_id}", "SNAPSHOT", donation_id=donation_id, project_id=payload.project_id,
            amount_usd=amount_usd, donor_name="" if payload.anonymous else (payload.donor_name or ""),
            anonymous=payload.anonymous, message=payload.message or "", status="CREATED", created_at=now)
        invoice = self._item(f"INVOICE#{invoice_id}", "STATE", invoice_id=invoice_id, entity_type="DONATION", entity_id=donation_id,
            project_id=payload.project_id, amount_usd=amount_usd, asset_id=MOCK_ASSET_ID, network_id=MOCK_NETWORK_ID,
            crypto_amount=crypto, crypto_base_units=base_units, status="CREATED", status_version=1,
            created_at=now, expires_at=now + MOCK_INVOICE_EXPIRY_SECONDS,
            checkout_capability_hash=hashlib.sha256(capability.encode()).hexdigest(), customer_rechecks=0,
            observation_state="NONE", finality_state="UNKNOWN", reconciliation_state="PENDING",
            receipt_eligibility="BLOCKED", fulfilment_eligibility="BLOCKED")
        quote = self._item(f"QUOTE#{invoice_id}", "SNAPSHOT", source="mock-usd-1-to-1", version="mock-v1", rate=MOCK_USD_RATE,
            quoted_at=now, expires_at=now + MOCK_INVOICE_EXPIRY_SECONDS, amount_usd=amount_usd,
            asset_id=MOCK_ASSET_ID, network_id=MOCK_NETWORK_ID, crypto_base_units=base_units, asset_decimals=MOCK_ASSET_DECIMALS)
        event = self._item(f"INVOICE#{invoice_id}", f"EVENT#{now:010d}#created", event_type="INVOICE_CREATED", status="CREATED", at=now)
        self._transact([self._put_action(donation), self._put_action(invoice), self._put_action(quote), self._put_action(event)])
        return response

    def _authorized_invoice(self, invoice_id: str, capability: str) -> dict[str, Any]:
        invoice = self.table.get_item(Key={"PK": f"INVOICE#{invoice_id}", "SK": "STATE"}, ConsistentRead=True).get("Item")
        if not invoice or not capability or not secrets.compare_digest(invoice["checkout_capability_hash"], hashlib.sha256(capability.encode()).hexdigest()):
            raise PermissionError
        if invoice["expires_at"] < int(time.time()) and invoice["status"] == "CREATED":
            # Expiry transition is an append-only event plus a conditional projection update.
            now = int(time.time())
            event = self._item(f"INVOICE#{invoice_id}", f"EVENT#{now:010d}#expired", event_type="INVOICE_EXPIRED", status="EXPIRED", at=now)
            try:
                self.client.transact_write_items(TransactItems=[
                    {"Update": {"TableName": self.table_name, "Key": {"PK": self._serializer.serialize(f"INVOICE#{invoice_id}"), "SK": self._serializer.serialize("STATE")},
                        "UpdateExpression": "SET #s = :expired, status_version = status_version + :one",
                        "ConditionExpression": "#s = :created AND status_version = :version AND expires_at <= :now",
                        "ExpressionAttributeNames": {"#s": "status"},
                        "ExpressionAttributeValues": {":expired": self._serializer.serialize("EXPIRED"), ":created": self._serializer.serialize("CREATED"), ":one": self._serializer.serialize(1), ":version": self._serializer.serialize(invoice["status_version"]), ":now": self._serializer.serialize(now)}}},
                    self._put_action(event),
                ])
                invoice["status"] = "EXPIRED"
            except ClientError:
                invoice = self.table.get_item(Key={"PK": f"INVOICE#{invoice_id}", "SK": "STATE"}, ConsistentRead=True)["Item"]
        return invoice

    def get_invoice_status(self, invoice_id: str, capability: str) -> dict[str, Any]:
        item = self._authorized_invoice(invoice_id, capability)
        return {"invoice_id": invoice_id, "status": item["status"], "observation_state": item["observation_state"],
            "finality_state": item["finality_state"], "reconciliation_state": item["reconciliation_state"],
            "receipt_eligibility": item["receipt_eligibility"], "fulfilment_eligibility": item["fulfilment_eligibility"],
            "customer_rechecks_remaining": max(0, 3 - int(item["customer_rechecks"]))}

    def customer_recheck(self, invoice_id: str, capability: str) -> dict[str, Any]:
        item = self._authorized_invoice(invoice_id, capability)
        now = int(time.time())
        event = self._item(f"INVOICE#{invoice_id}", f"EVENT#{now:010d}#recheck#{uuid.uuid4().hex}", event_type="CUSTOMER_RECHECK_REQUESTED", at=now)
        key = {"PK": self._serializer.serialize(f"INVOICE#{invoice_id}"), "SK": self._serializer.serialize("STATE")}
        try:
            self.client.transact_write_items(TransactItems=[
                {"Update": {"TableName": self.table_name, "Key": key,
                    "UpdateExpression": "SET customer_rechecks = customer_rechecks + :one",
                    "ConditionExpression": "customer_rechecks < :limit AND status_version = :version",
                    "ExpressionAttributeValues": {":one": self._serializer.serialize(1), ":limit": self._serializer.serialize(3), ":version": self._serializer.serialize(item["status_version"])}}},
                self._put_action(event),
            ])
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "TransactionCanceledException":
                raise ConditionalConflict from exc
            raise
        return self.get_invoice_status(invoice_id, capability)
