from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Mapping
from urllib.parse import urlparse

MOCK_NETWORK_ID = "ZNQ-MOCKNET-1"
MOCK_ASSET_ID = "ZNQ-MOCK-USD6"
MOCK_ASSET_DECIMALS = 6
MOCK_USD_RATE = "1"
MOCK_INVOICE_EXPIRY_SECONDS = 1800
CHECKOUT_CAPABILITY_SECONDS = 24 * 60 * 60
LOOPBACK_HOSTS = {"127.0.0.1", "::1", "localhost"}
TRUTHY = {"1", "true", "yes", "on"}


class ConfigurationError(ValueError):
    """Raised when configuration could enable an unsafe environment or capability."""


@dataclass(frozen=True)
class Settings:
    app_env: str
    mock_mode: bool
    mock_network_id: str
    mock_asset_id: str
    bind_host: str
    dev_admin_token: str
    dynamodb_endpoint_url: str
    dynamodb_table_name: str
    project_id: str
    project_hmac_secret: str
    authorized_project_ids: tuple[str, ...]


def settings_from_mapping(env: Mapping[str, str]) -> Settings:
    if env.get("APP_ENV") != "development":
        raise ConfigurationError("APP_ENV must be exactly 'development'.")
    if env.get("MOCK_MODE", "").lower() not in TRUTHY:
        raise ConfigurationError("MOCK_MODE must be enabled.")

    forbidden_name_parts = ("PRIVATE_KEY", "SEED_PHRASE", "SIGNING", "RPC_URL", "WITHDRAWAL", "FORWARDING", "MAINNET")
    forbidden_live_values = {"1", "true", "yes", "on", "enabled", "production", "live"}
    for key, value in env.items():
        normalized = re.sub(r"[^A-Z0-9]", "_", key.upper())
        normalized_value = value.strip().lower()
        if any(part in normalized for part in forbidden_name_parts) and normalized_value:
            raise ConfigurationError(f"Prohibited signing/provider configuration is present: {key}.")
        if any(part in normalized for part in ("LIVE_PAYMENT", "PRODUCTION_NETWORK", "PRODUCTION_ASSET")) and normalized_value in forbidden_live_values:
            raise ConfigurationError("Live-payment or production-network configuration is prohibited.")
        if normalized in {"NETWORK_ID", "BLOCKCHAIN_NETWORK", "CHAIN_ID"} and value and value != MOCK_NETWORK_ID:
            raise ConfigurationError(f"Unsupported network configuration: {key}.")
        if normalized in {"ASSET_ID", "TOKEN_CONTRACT_ADDRESS"} and value:
            raise ConfigurationError(f"Alternate asset configuration is prohibited: {key}.")

    network_id = env.get("MOCK_NETWORK_ID", "")
    asset_id = env.get("MOCK_ASSET_ID", "")
    if network_id != MOCK_NETWORK_ID:
        raise ConfigurationError("Only the approved fictional mock network is permitted.")
    if asset_id != MOCK_ASSET_ID:
        raise ConfigurationError("Only the approved fictional mock asset is permitted.")

    bind_host = env.get("BIND_HOST", "")
    if bind_host not in LOOPBACK_HOSTS:
        raise ConfigurationError("BIND_HOST must be a loopback host for isolated local development.")

    admin_token = env.get("ZNQ_DEV_ADMIN_TOKEN", "")
    if len(admin_token) < 32:
        raise ConfigurationError("ZNQ_DEV_ADMIN_TOKEN must contain at least 32 characters.")

    endpoint = env.get("DYNAMODB_ENDPOINT_URL", "")
    parsed = urlparse(endpoint)
    if parsed.scheme != "http" or parsed.hostname not in LOOPBACK_HOSTS or not parsed.port:
        raise ConfigurationError("DYNAMODB_ENDPOINT_URL must point to a local DynamoDB emulator over HTTP.")
    table = env.get("DYNAMODB_TABLE_NAME", "")
    if not table or not table.startswith("znq-mock-"):
        raise ConfigurationError("DYNAMODB_TABLE_NAME must use the znq-mock- prefix.")

    project_id = env.get("ZNQ_PROJECT_ID", "")
    project_secret = env.get("ZNQ_PROJECT_HMAC_SECRET", "")
    if not project_id or len(project_secret) < 32:
        raise ConfigurationError("A mock project ID and HMAC secret of at least 32 characters are required.")
    configured_projects = tuple(sorted(set(filter(None, (item.strip() for item in env.get("ZNQ_AUTHORIZED_PROJECT_IDS", project_id).split(","))))))
    if project_id not in configured_projects or any(not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", item) for item in configured_projects):
        raise ConfigurationError("Authorized ZNQ project identifiers are invalid or omit ZNQ_PROJECT_ID.")

    return Settings(
        app_env="development", mock_mode=True, mock_network_id=network_id, mock_asset_id=asset_id,
        bind_host=bind_host, dev_admin_token=admin_token, dynamodb_endpoint_url=endpoint,
        dynamodb_table_name=table, project_id=project_id, project_hmac_secret=project_secret,
        authorized_project_ids=configured_projects,
    )


def settings_from_environment() -> Settings:
    return settings_from_mapping(os.environ)
