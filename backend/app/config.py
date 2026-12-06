from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Mapping

MOCK_NETWORK_ID = "ZNQ-MOCKNET-1"
MOCK_ASSET_ID = "ZNQ-MOCK-USD6"
MOCK_ASSET_DECIMALS = 6
MOCK_USD_RATE = "1"
MOCK_INVOICE_EXPIRY_SECONDS = 1800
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


def settings_from_mapping(env: Mapping[str, str]) -> Settings:
    app_env = env.get("APP_ENV", "")
    if app_env != "development":
        raise ConfigurationError("APP_ENV must be exactly 'development'.")

    if env.get("MOCK_MODE", "").lower() not in TRUTHY:
        raise ConfigurationError("MOCK_MODE must be enabled.")

    # Fail closed on common live payment or signing configuration names. Values are never logged.
    for key, value in env.items():
        normalized = re.sub(r"[^A-Z0-9]", "_", key.upper())
        if not value:
            continue
        if any(marker in normalized for marker in ("PRIVATE_KEY", "SEED_PHRASE", "SIGNING", "RPC_URL", "WITHDRAWAL")):
            raise ConfigurationError(f"Prohibited signing/provider configuration is present: {key}.")
        if "LIVE_PAYMENT" in normalized and value.lower() in TRUTHY:
            raise ConfigurationError("Live-payment configuration is prohibited.")
        if "MAINNET" in normalized and value.lower() in TRUTHY:
            raise ConfigurationError("Production network configuration is prohibited.")

    network_id = env.get("MOCK_NETWORK_ID", "")
    if network_id != MOCK_NETWORK_ID:
        raise ConfigurationError("Only the approved fictional mock network is permitted.")

    asset_id = env.get("MOCK_ASSET_ID", "")
    if asset_id != MOCK_ASSET_ID:
        raise ConfigurationError("Only the approved fictional mock asset is permitted.")

    # Reject alternate conventional network/asset settings instead of silently ignoring them.
    for key in ("NETWORK_ID", "BLOCKCHAIN_NETWORK", "CHAIN_ID"):
        if env.get(key) and env[key] != MOCK_NETWORK_ID:
            raise ConfigurationError(f"Unsupported network configuration: {key}.")
    for key in ("ASSET_ID", "TOKEN_CONTRACT_ADDRESS"):
        if env.get(key):
            raise ConfigurationError(f"Real or alternate asset configuration is prohibited: {key}.")

    bind_host = env.get("BIND_HOST", "")
    if bind_host not in LOOPBACK_HOSTS:
        raise ConfigurationError("BIND_HOST must be a loopback host for isolated local development.")

    admin_token = env.get("ZNQ_DEV_ADMIN_TOKEN", "")
    if len(admin_token) < 32:
        raise ConfigurationError("ZNQ_DEV_ADMIN_TOKEN must contain at least 32 characters.")

    return Settings(
        app_env=app_env,
        mock_mode=True,
        mock_network_id=network_id,
        mock_asset_id=asset_id,
        bind_host=bind_host,
        dev_admin_token=admin_token,
    )


def settings_from_environment() -> Settings:
    return settings_from_mapping(os.environ)
