"""Downloadable diagnostics intentionally omit accounts, keys and content."""

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import DOMAIN


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry: ConfigEntry):
    coordinator = hass.data.get(DOMAIN, {}).get(entry.entry_id)
    return (
        await coordinator.async_get_diagnostics() if coordinator else {"loaded": False}
    )
