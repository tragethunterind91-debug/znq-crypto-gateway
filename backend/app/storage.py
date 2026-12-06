from __future__ import annotations

import hashlib
import json
import secrets
import time
import uuid
from decimal import Decimal
from typing import Any

import boto3
from boto3.dynamodb.types import TypeSerializer
from botocore.exceptions import ClientError

from .config import CHECKOUT_CAPABILITY_SECONDS, MOCK_ASSET_DECIMALS, MOCK_ASSET_ID, MOCK_INVOICE_EXPIRY_SECONDS, MOCK_NETWORK_ID, MOCK_USD_RATE
from .contracts import DonationInvoiceRequest, ProductInvoiceRequest
from .money import calculate_exact_mock_crypto, parse_amount
from .pricing import ProductQuote


class ConditionalConflict(Exception):
    pass


class IdempotencyConflict(Exception):
    pass


class CapabilityExpired(Exception):
    pass


class ProjectNotAuthorized(Exception):
    pass


class DynamoRepository:
    """Mock-development DynamoDB repository; immutable history is application-enforced append-only."""

    def __init__(self, endpoint_url: str, table_name: str, dynamodb_resource: Any | None = None, authorized_project_ids: tuple[str, ...] | None = None) -> None:
        self.resource = dynamodb_resource or boto3.resource("dynamodb", endpoint_url=endpoint_url, region_name="us-east-1", aws_access_key_id="local", aws_secret_access_key="local")
        self.table_name = table_name
        self.table = self.resource.Table(table_name)
        self.client = self.resource.meta.client
        self._serializer = TypeSerializer()
        self.authorized_project_ids = authorized_project_ids or ()
        try:
            self.table.load()
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") != "ResourceNotFoundException":
                raise
            self.resource.create_table(TableName=table_name, KeySchema=[{"AttributeName":"PK","KeyType":"HASH"},{"AttributeName":"SK","KeyType":"RANGE"}], AttributeDefinitions=[{"AttributeName":"PK","AttributeType":"S"},{"AttributeName":"SK","AttributeType":"S"}], BillingMode="PAY_PER_REQUEST").wait_until_exists()

    @staticmethod
    def _item(pk: str, sk: str, **fields: Any) -> dict[str, Any]:
        return {"PK": pk, "SK": sk, **fields}

    def _put_action(self, item: dict[str, Any]) -> dict[str, Any]:
        return {"Put":{"TableName":self.table_name,"Item":{key:self._serializer.serialize(value) for key,value in item.items()},"ConditionExpression":"attribute_not_exists(PK)"}}

    def _transact(self, actions: list[dict[str, Any]]) -> None:
        self.client.transact_write_items(TransactItems=actions)

    @staticmethod
    def _idem_pk(scope: str, key: str) -> str:
        return f"IDEMPOTENCY#{scope}#{hashlib.sha256(key.encode()).hexdigest()}"

    @staticmethod
    def donation_request_digest(payload: DonationInvoiceRequest) -> str:
        canonical = payload.model_dump(mode="json", exclude_none=False)
        return hashlib.sha256(json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    def claim_nonce(self, project_id: str, nonce: str, expires_at: int, idempotency_key: str = "", request_digest: str = "") -> None:
        try:
            self.table.put_item(Item=self._item(f"NONCE#{project_id}#{nonce}", "CLAIM", expires_at=expires_at, idempotency_key_hash=hashlib.sha256(idempotency_key.encode()).hexdigest(), request_digest=request_digest), ConditionExpression="attribute_not_exists(PK)")
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                raise ConditionalConflict from exc
            raise

    def get_idempotent_result(self, scope: str, key: str, digest: str) -> dict[str, Any] | None:
        record = self.table.get_item(Key={"PK":self._idem_pk(scope,key),"SK":"RESULT"},ConsistentRead=True).get("Item")
        if record is None:
            return None
        if record.get("request_digest") != digest:
            raise IdempotencyConflict
        invoice_id = record["invoice_id"]
        return self._rotate_capability(invoice_id, digest, record["safe_response"])

    def _rotate_capability(self, invoice_id: str, digest: str, safe_response: dict[str, Any]) -> dict[str, Any]:
        for _ in range(5):
            item = self.table.get_item(Key={"PK":f"INVOICE#{invoice_id}","SK":"STATE"},ConsistentRead=True).get("Item")
            if not item:
                raise ConditionalConflict("Idempotency record references a missing invoice")
            now = int(time.time())
            expires = int(item["checkout_capability_expires_at"])
            if expires <= now or item.get("revoked_at"):
                raise CapabilityExpired
            capability = secrets.token_urlsafe(32)
            try:
                self.table.update_item(
                    Key={"PK":f"INVOICE#{invoice_id}","SK":"STATE"},
                    UpdateExpression="SET capability_hash = :new_hash, capability_version = capability_version + :one",
                    ConditionExpression="capability_hash = :old_hash AND capability_version = :version AND checkout_capability_expires_at > :now AND attribute_not_exists(revoked_at)",
                    ExpressionAttributeValues={":new_hash":hashlib.sha256(capability.encode()).hexdigest(),":old_hash":item["capability_hash"],":one":1,":version":item["capability_version"],":now":now},
                )
                return {**safe_response,"checkout_capability":capability,"capability_expires_at":expires}
            except ClientError as exc:
                if exc.response.get("Error",{}).get("Code") != "ConditionalCheckFailedException":
                    raise
        raise ConditionalConflict("Capability rotation contention")

    @staticmethod
    def _mock_address(invoice_id: str) -> str:
        fingerprint = hashlib.sha256(invoice_id.encode()).hexdigest()[:40].upper()
        return f"MOCK_ONLY_{MOCK_NETWORK_ID}_{fingerprint}"

    def retire_address(self, address: str, invoice_id: str) -> None:
        normalized = address.upper()
        try:
            self.table.update_item(
                Key={"PK":f"ADDRESS#{MOCK_NETWORK_ID}#{normalized}","SK":"CLAIM"},
                UpdateExpression="SET #state = :retired, retired_at = :now",
                ConditionExpression="#state = :active AND invoice_id = :invoice",
                ExpressionAttributeNames={"#state":"state"},
                ExpressionAttributeValues={":retired":"RETIRED",":active":"ACTIVE",":invoice":invoice_id,":now":int(time.time())},
            )
        except ClientError as exc:
            if exc.response.get("Error",{}).get("Code") == "ConditionalCheckFailedException":
                raise ConditionalConflict("Address is absent, belongs to another invoice, or is already retired") from exc
            raise

    def _idempotency_and_address_actions(self, project_id: str, idempotency_key: str, digest: str, invoice_id: str, response: dict[str, Any], address: str) -> list[dict[str, Any]]:
        idem = self._item(self._idem_pk(project_id,idempotency_key),"RESULT",request_digest=digest,invoice_id=invoice_id,safe_response=response)
        normalized = address.upper()
        address_claim = self._item(f"ADDRESS#{MOCK_NETWORK_ID}#{normalized}","CLAIM",invoice_id=invoice_id,state="ACTIVE",created_at=int(time.time()))
        allocation_id = f"alloc_{uuid.uuid4().hex}"
        allocation = self._item(f"ALLOCATION#{allocation_id}","RECORD",allocation_id=allocation_id,invoice_id=invoice_id,network_id=MOCK_NETWORK_ID,address=address,state="ACTIVE",created_at=int(time.time()))
        invoice_mapping = self._item(f"INVOICE#{invoice_id}","ADDRESS_ALLOCATION",allocation_id=allocation_id,address=address,network_id=MOCK_NETWORK_ID)
        return [self._put_action(idem),self._put_action(address_claim),self._put_action(allocation),self._put_action(invoice_mapping)]

    def create_product_invoice(self, payload: ProductInvoiceRequest, quote: ProductQuote, idempotency_key: str, request_digest: str) -> dict[str, Any]:
        prior = self.get_idempotent_result(payload.project_id,idempotency_key,request_digest)
        if prior is not None:
            return prior
        final_usd, _ = parse_amount(quote.final_payable_usd,2)
        crypto, base_units = calculate_exact_mock_crypto(final_usd)
        now = int(time.time())
        invoice_id, order_id = f"inv_{uuid.uuid4().hex}",f"ord_{uuid.uuid4().hex}"
        capability = secrets.token_urlsafe(32)
        capability_expiry = now + CHECKOUT_CAPABILITY_SECONDS
        address = self._mock_address(invoice_id)
        safe_response = {"invoice_id":invoice_id,"entity_id":order_id,"type":"PRODUCT","project_id":payload.project_id,"amount_usd":final_usd,"asset_id":MOCK_ASSET_ID,"network_id":MOCK_NETWORK_ID,"crypto_amount":crypto,"crypto_base_units":str(base_units),"status":"CREATED","created_at":now,"expires_at":now+MOCK_INVOICE_EXPIRY_SECONDS,"mock_address":address}
        response = {**safe_response,"checkout_capability":capability,"capability_expires_at":capability_expiry}
        invoice = self._item(f"INVOICE#{invoice_id}","STATE",invoice_id=invoice_id,entity_type="PRODUCT",entity_id=order_id,project_id=payload.project_id,amount_usd=final_usd,asset_id=MOCK_ASSET_ID,network_id=MOCK_NETWORK_ID,crypto_amount=crypto,crypto_base_units=base_units,status="CREATED",status_version=1,created_at=now,expires_at=now+MOCK_INVOICE_EXPIRY_SECONDS,capability_hash=hashlib.sha256(capability.encode()).hexdigest(),capability_version=1,checkout_capability_expires_at=capability_expiry,customer_rechecks=0,observation_state="NONE",finality_state="UNKNOWN",reconciliation_state="PENDING",receipt_eligibility="BLOCKED",fulfilment_eligibility="BLOCKED")
        order = self._item(f"ORDER#{order_id}","SNAPSHOT",order_id=order_id,external_order_id=payload.external_order_id,project_id=payload.project_id,user_id=payload.user_id or "",product_id=payload.product_id,original_price_usd=quote.original_price_usd,discount_usd=quote.discount_usd,offer_id=quote.offer_id or "",final_payable_usd=final_usd,created_at=now)
        quote_item = self._item(f"QUOTE#{invoice_id}","SNAPSHOT",source=quote.source,version=quote.version,rate=MOCK_USD_RATE,quoted_at=now,expires_at=now+MOCK_INVOICE_EXPIRY_SECONDS,amount_usd=final_usd,asset_id=MOCK_ASSET_ID,network_id=MOCK_NETWORK_ID,crypto_base_units=base_units,asset_decimals=MOCK_ASSET_DECIMALS)
        event = self._item(f"INVOICE#{invoice_id}",f"EVENT#{now:010d}#created",event_type="INVOICE_CREATED",status="CREATED",at=now)
        external_claim = self._item(f"EXTERNALORDER#{payload.project_id}#{payload.external_order_id}","CLAIM",order_id=order_id,invoice_id=invoice_id)
        actions = [self._put_action(order),self._put_action(invoice),self._put_action(quote_item),self._put_action(event),self._put_action(external_claim)]
        actions.extend(self._idempotency_and_address_actions(payload.project_id,idempotency_key,request_digest,invoice_id,safe_response,address))
        try:
            self._transact(actions)
        except ClientError as exc:
            prior = self.get_idempotent_result(payload.project_id,idempotency_key,request_digest)
            if prior is not None:
                return prior
            if exc.response.get("Error",{}).get("Code") == "TransactionCanceledException":
                raise ConditionalConflict from exc
            raise
        return response

    def create_donation_invoice(self, payload: DonationInvoiceRequest, idempotency_key: str) -> dict[str, Any]:
        if payload.project_id not in self.authorized_project_ids:
            raise ProjectNotAuthorized
        digest = self.donation_request_digest(payload)
        prior = self.get_idempotent_result(payload.project_id,idempotency_key,digest)
        if prior is not None:
            return prior
        amount_usd, _ = parse_amount(payload.amount_usd,2)
        if Decimal(amount_usd) < Decimal("0.01"):
            raise ValueError("Donation is below the minimum")
        crypto, base_units = calculate_exact_mock_crypto(amount_usd)
        now = int(time.time())
        donation_id, invoice_id = f"don_{uuid.uuid4().hex}",f"inv_{uuid.uuid4().hex}"
        capability = secrets.token_urlsafe(32)
        capability_expiry = now + CHECKOUT_CAPABILITY_SECONDS
        address = self._mock_address(invoice_id)
        safe_response = {"invoice_id":invoice_id,"entity_id":donation_id,"type":"DONATION","project_id":payload.project_id,"amount_usd":amount_usd,"asset_id":MOCK_ASSET_ID,"network_id":MOCK_NETWORK_ID,"crypto_amount":crypto,"crypto_base_units":str(base_units),"status":"CREATED","created_at":now,"expires_at":now+MOCK_INVOICE_EXPIRY_SECONDS,"mock_address":address}
        response = {**safe_response,"checkout_capability":capability,"capability_expires_at":capability_expiry}
        donation = self._item(f"DONATION#{donation_id}","SNAPSHOT",donation_id=donation_id,project_id=payload.project_id,amount_usd=amount_usd,donor_name="" if payload.anonymous else (payload.donor_name or ""),anonymous=payload.anonymous,message=payload.message or "",status="CREATED",created_at=now)
        invoice = self._item(f"INVOICE#{invoice_id}","STATE",invoice_id=invoice_id,entity_type="DONATION",entity_id=donation_id,project_id=payload.project_id,amount_usd=amount_usd,asset_id=MOCK_ASSET_ID,network_id=MOCK_NETWORK_ID,crypto_amount=crypto,crypto_base_units=base_units,status="CREATED",status_version=1,created_at=now,expires_at=now+MOCK_INVOICE_EXPIRY_SECONDS,capability_hash=hashlib.sha256(capability.encode()).hexdigest(),capability_version=1,checkout_capability_expires_at=capability_expiry,customer_rechecks=0,observation_state="NONE",finality_state="UNKNOWN",reconciliation_state="PENDING",receipt_eligibility="BLOCKED",fulfilment_eligibility="BLOCKED")
        quote = self._item(f"QUOTE#{invoice_id}","SNAPSHOT",source="mock-usd-1-to-1",version="mock-v1",rate=MOCK_USD_RATE,quoted_at=now,expires_at=now+MOCK_INVOICE_EXPIRY_SECONDS,amount_usd=amount_usd,asset_id=MOCK_ASSET_ID,network_id=MOCK_NETWORK_ID,crypto_base_units=base_units,asset_decimals=MOCK_ASSET_DECIMALS)
        event = self._item(f"INVOICE#{invoice_id}",f"EVENT#{now:010d}#created",event_type="INVOICE_CREATED",status="CREATED",at=now)
        actions = [self._put_action(donation),self._put_action(invoice),self._put_action(quote),self._put_action(event)]
        actions.extend(self._idempotency_and_address_actions(payload.project_id,idempotency_key,digest,invoice_id,safe_response,address))
        try:
            self._transact(actions)
        except ClientError as exc:
            prior = self.get_idempotent_result(payload.project_id,idempotency_key,digest)
            if prior is not None:
                return prior
            if exc.response.get("Error",{}).get("Code") == "TransactionCanceledException":
                raise ConditionalConflict from exc
            raise
        return response

    def _authorized_invoice(self, invoice_id: str, capability: str) -> dict[str, Any]:
        item = self.table.get_item(Key={"PK":f"INVOICE#{invoice_id}","SK":"STATE"},ConsistentRead=True).get("Item")
        if not item or not capability:
            raise PermissionError
        now = int(time.time())
        if item.get("revoked_at") or int(item.get("checkout_capability_expires_at",0)) <= now:
            raise CapabilityExpired
        candidate = hashlib.sha256(capability.encode()).hexdigest()
        if not secrets.compare_digest(item["capability_hash"],candidate):
            raise PermissionError
        if item["expires_at"] <= now and item["status"] == "CREATED":
            self._expire_invoice(invoice_id,item,now)
            item = self.table.get_item(Key={"PK":f"INVOICE#{invoice_id}","SK":"STATE"},ConsistentRead=True)["Item"]
        return item

    def _expire_invoice(self, invoice_id: str, item: dict[str, Any], now: int) -> None:
        event_id = uuid.uuid4().hex
        event = self._item(f"INVOICE#{invoice_id}",f"EVENT#{now:010d}#expired#{event_id}",event_type="INVOICE_EXPIRED",status="EXPIRED",at=now)
        key = {"PK":self._serializer.serialize(f"INVOICE#{invoice_id}"),"SK":self._serializer.serialize("STATE")}
        try:
            self.client.transact_write_items(TransactItems=[
                {"Update":{"TableName":self.table_name,"Key":key,"UpdateExpression":"SET #s = :expired, status_version = status_version + :one","ConditionExpression":"#s = :created AND status_version = :version AND expires_at <= :now","ExpressionAttributeNames":{"#s":"status"},"ExpressionAttributeValues":{":expired":self._serializer.serialize("EXPIRED"),":created":self._serializer.serialize("CREATED"),":one":self._serializer.serialize(1),":version":self._serializer.serialize(item["status_version"]),":now":self._serializer.serialize(now)}}},
                self._put_action(event),
            ])
        except ClientError as exc:
            if exc.response.get("Error",{}).get("Code") != "TransactionCanceledException":
                raise

    def get_invoice_status(self, invoice_id: str, capability: str) -> dict[str, Any]:
        item = self._authorized_invoice(invoice_id,capability)
        return {"invoice_id":invoice_id,"status":item["status"],"observation_state":item["observation_state"],"finality_state":item["finality_state"],"reconciliation_state":item["reconciliation_state"],"receipt_eligibility":item["receipt_eligibility"],"fulfilment_eligibility":item["fulfilment_eligibility"],"customer_rechecks_remaining":max(0,3-int(item["customer_rechecks"]))}

    def customer_recheck(self, invoice_id: str, capability: str) -> dict[str, Any]:
        item = self._authorized_invoice(invoice_id,capability)
        now = int(time.time())
        event = self._item(f"INVOICE#{invoice_id}",f"EVENT#{now:010d}#recheck#{uuid.uuid4().hex}",event_type="CUSTOMER_RECHECK_REQUESTED",at=now)
        key = {"PK":self._serializer.serialize(f"INVOICE#{invoice_id}"),"SK":self._serializer.serialize("STATE")}
        try:
            self.client.transact_write_items(TransactItems=[
                {"Update":{"TableName":self.table_name,"Key":key,"UpdateExpression":"SET customer_rechecks = customer_rechecks + :one","ConditionExpression":"customer_rechecks < :limit AND status_version = :version AND checkout_capability_expires_at > :now AND attribute_not_exists(revoked_at)","ExpressionAttributeValues":{":one":self._serializer.serialize(1),":limit":self._serializer.serialize(3),":version":self._serializer.serialize(item["status_version"]),":now":self._serializer.serialize(now)}}},
                self._put_action(event),
            ])
        except ClientError as exc:
            if exc.response.get("Error",{}).get("Code") == "TransactionCanceledException":
                raise ConditionalConflict from exc
            raise
        return self.get_invoice_status(invoice_id,capability)
