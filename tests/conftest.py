import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.shelfshare.api import SUMMARY_KEYS


@pytest.fixture(autouse=True)
def custom_integrations(enable_custom_integrations):
    yield


@pytest.fixture
def summary():
    return {
        "user": {"id": "account-one"},
        "generated_at": "2026-10-28T10:00:00+00:00",
        "summary": {key: 0 for key in SUMMARY_KEYS},
    }


@pytest.fixture
def entry(hass):
    value = MockConfigEntry(
        domain="shelfshare",
        title="Game room",
        unique_id="https://example.com|account-one",
        data={
            "base_url": "https://example.com",
            "api_key": "private-key",
            "account_id": "account-one",
        },
    )
    value.add_to_hass(hass)
    return value
