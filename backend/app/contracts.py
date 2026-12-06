from pydantic import BaseModel, ConfigDict, Field, field_validator

from .money import MoneyError, parse_amount


class AdminSessionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dev_token: str = Field(min_length=32, max_length=256)


class AdminSessionResponse(BaseModel):
    authenticated: bool
    role: str
    environment: str


class HealthResponse(BaseModel):
    status: str
    mode: str


class ProductInvoiceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project_id: str = Field(min_length=1, max_length=64)
    external_order_id: str = Field(min_length=1, max_length=128)
    product_id: str = Field(min_length=1, max_length=128)
    user_id: str | None = Field(default=None, max_length=128)
    asset_id: str = "ZNQ-MOCK-USD6"
    network_id: str = "ZNQ-MOCKNET-1"


class DonationInvoiceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project_id: str = Field(min_length=1, max_length=64)
    amount_usd: str = Field(min_length=1, max_length=40)
    anonymous: bool = True
    donor_name: str | None = Field(default=None, max_length=100)
    message: str | None = Field(default=None, max_length=500)
    asset_id: str = "ZNQ-MOCK-USD6"
    network_id: str = "ZNQ-MOCKNET-1"

    @field_validator("amount_usd")
    @classmethod
    def validate_donation_amount(cls, value: str) -> str:
        try:
            normalized, _ = parse_amount(value, 2)
        except MoneyError as exc:
            raise ValueError("Donation amount must be a positive USD amount with at most two decimal places") from exc
        if normalized < "0.01":
            raise ValueError("Donation minimum is USD 0.01")
        return normalized


class InvoiceCreatedResponse(BaseModel):
    invoice_id: str
    entity_id: str
    type: str
    project_id: str
    amount_usd: str
    asset_id: str
    network_id: str
    crypto_amount: str
    crypto_base_units: str
    status: str
    created_at: int
    expires_at: int
    mock_address: str
    checkout_capability: str
    capability_expires_at: int


class InvoiceStatusResponse(BaseModel):
    invoice_id: str
    status: str
    observation_state: str
    finality_state: str
    reconciliation_state: str
    receipt_eligibility: str
    fulfilment_eligibility: str
    customer_rechecks_remaining: int
