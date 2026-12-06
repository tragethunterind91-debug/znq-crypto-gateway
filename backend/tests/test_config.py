import pytest

from app.config import ConfigurationError, MOCK_ASSET_ID, MOCK_NETWORK_ID, settings_from_mapping


def valid_environment(**overrides: str) -> dict[str, str]:
    env = {
        "APP_ENV": "development",
        "MOCK_MODE": "true",
        "MOCK_NETWORK_ID": MOCK_NETWORK_ID,
        "MOCK_ASSET_ID": MOCK_ASSET_ID,
        "BIND_HOST": "127.0.0.1",
        "ZNQ_DEV_ADMIN_TOKEN": "local-only-test-token-that-is-long-enough",
    }
    env.update(overrides)
    return env


def test_accepts_only_explicit_local_mock_configuration() -> None:
    settings = settings_from_mapping(valid_environment())
    assert settings.app_env == "development"
    assert settings.mock_mode is True
    assert settings.mock_network_id == MOCK_NETWORK_ID
    assert settings.mock_asset_id == MOCK_ASSET_ID


@pytest.mark.parametrize(
    "overrides",
    [
        {"APP_ENV": "production"},
        {"APP_ENV": "testnet"},
        {"MOCK_MODE": "false"},
        {"MOCK_NETWORK_ID": "ethereum-mainnet"},
        {"MOCK_NETWORK_ID": "1"},
        {"MOCK_ASSET_ID": "USDC"},
        {"NETWORK_ID": "1"},
        {"ASSET_ID": "USDC"},
        {"TOKEN_CONTRACT_ADDRESS": "0xabc"},
        {"LIVE_PAYMENT_MODE": "true"},
        {"WALLET_SIGNING_ENABLED": "false"},
        {"WALLET_PRIVATE_KEY": "secret"},
        {"BLOCKCHAIN_RPC_URL": "https://example.invalid"},
        {"BIND_HOST": "0.0.0.0"},
        {"ZNQ_DEV_ADMIN_TOKEN": "short"},
    ],
)
def test_rejects_unsafe_or_non_mock_configuration(overrides: dict[str, str]) -> None:
    with pytest.raises(ConfigurationError):
        settings_from_mapping(valid_environment(**overrides))


def test_rejects_missing_required_configuration() -> None:
    with pytest.raises(ConfigurationError):
        settings_from_mapping({})
