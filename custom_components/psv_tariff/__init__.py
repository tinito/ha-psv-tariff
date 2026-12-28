"""PSV Tariff: what the natural gas costs under an Italian PSV-indexed contract."""
from __future__ import annotations

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType

from .const import DOMAIN, SERVICE_CALCULATE_BILL, SERVICE_SET_COUNTERS
from .coordinator import PsvTariffCoordinator
from .gme import GmeError

PLATFORMS = [Platform.SENSOR]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

type PsvTariffConfigEntry = ConfigEntry[PsvTariffCoordinator]

SMC = vol.All(vol.Coerce(float), vol.Range(min=0))
CALCULATE_BILL_SCHEMA = vol.Schema({
    vol.Optional("config_entry_id"): cv.string,
    vol.Required("month"): cv.matches_regex(r"^\d{4}-(0[1-9]|1[0-2])$"),
    vol.Required("smc"): SMC,
    vol.Optional("smc_year", default=0): SMC,
    vol.Optional("expected_total"): vol.Coerce(float),
})
SET_COUNTERS_SCHEMA = vol.Schema({
    vol.Optional("config_entry_id"): cv.string,
    vol.Optional("smc_month"): SMC,
    vol.Optional("smc_year"): SMC,
})


def _coordinator(hass: HomeAssistant, call: ServiceCall) -> PsvTariffCoordinator:
    entries = [e for e in hass.config_entries.async_loaded_entries(DOMAIN)
               if call.data.get("config_entry_id") in (None, e.entry_id)]
    if len(entries) != 1:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="choose_entry")
    return entries[0].runtime_data


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the integration's services."""

    async def calculate_bill(call: ServiceCall) -> ServiceResponse:
        coordinator = _coordinator(hass, call)
        year, month = (int(part) for part in call.data["month"].split("-"))
        try:
            result = await coordinator.async_calculate_bill(year, month, call.data["smc"], call.data["smc_year"])
        except (GmeError, TimeoutError, OSError) as err:
            raise HomeAssistantError(f"PSV prices not available: {err}") from err
        if "expected_total" in call.data:
            result["expected_total"] = call.data["expected_total"]
            result["difference"] = round(result["total"] - call.data["expected_total"], 2)
        return result

    async def set_counters(call: ServiceCall) -> None:
        _coordinator(hass, call).async_set_counters(call.data.get("smc_month"), call.data.get("smc_year"))

    hass.services.async_register(DOMAIN, SERVICE_CALCULATE_BILL, calculate_bill, schema=CALCULATE_BILL_SCHEMA,
                                 supports_response=SupportsResponse.ONLY)
    hass.services.async_register(DOMAIN, SERVICE_SET_COUNTERS, set_counters, schema=SET_COUNTERS_SCHEMA)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: PsvTariffConfigEntry) -> bool:
    coordinator = PsvTariffCoordinator(hass, entry)
    await coordinator.async_setup()
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: PsvTariffConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
