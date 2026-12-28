"""Config flow: gas sensor, conversion to Smc, Smc of the year so far, and contract (YAML)."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlowWithReload
from homeassistant.core import callback
from homeassistant.helpers.selector import (EntitySelector, EntitySelectorConfig, NumberSelector,
                                            NumberSelectorConfig, NumberSelectorMode, ObjectSelector)

from .const import (CONF_CONTRACT, CONF_CORRECTION_FACTOR, CONF_GAS_SENSOR, CONF_KWH_PER_SMC, CONF_SMC_YEAR,
                    DEFAULT_CORRECTION_FACTOR, DEFAULT_KWH_PER_SMC, DOMAIN)
from .contract import ContractError
from .coordinator import check_contract

EXAMPLE_CONTRACT = {
    "name": "My gas contract",
    "vars": {"index": "{{ psv * 10.875 / 1000 }}", "spread": 0.09},
    "per_smc": {"sale": "{{ index + spread + 0.007946 + 0.025212 }}", "network": 0.28},
    "per_month": {"sale": 5.50, "network": 3.97},
    "excise": "national",
    "regional_surcharge": 0,
    "vat": "domestic",
}


def _number(minimum: float, maximum: float, step: float | str = "any", unit: str | None = None) -> NumberSelector:
    config = NumberSelectorConfig(min=minimum, max=maximum, step=step, mode=NumberSelectorMode.BOX)
    if unit:
        config["unit_of_measurement"] = unit
    return NumberSelector(config)


def _schema(values: Mapping[str, Any], *, with_year: bool) -> vol.Schema:
    sensor = values.get(CONF_GAS_SENSOR)
    fields: dict[Any, Any] = {
        (vol.Required(CONF_GAS_SENSOR, default=sensor) if sensor else vol.Required(CONF_GAS_SENSOR)):
            EntitySelector(EntitySelectorConfig(domain="sensor", device_class=["gas", "energy"])),
        vol.Required(CONF_CORRECTION_FACTOR, default=values.get(CONF_CORRECTION_FACTOR, DEFAULT_CORRECTION_FACTOR)):
            _number(0.5, 1.5),
        vol.Required(CONF_KWH_PER_SMC, default=values.get(CONF_KWH_PER_SMC, DEFAULT_KWH_PER_SMC)):
            _number(5, 15, unit="kWh/Smc"),
    }
    if with_year:
        fields[vol.Required(CONF_SMC_YEAR, default=values.get(CONF_SMC_YEAR, 0))] = _number(0, 1000000, unit="Smc")
    fields[vol.Required(CONF_CONTRACT, default=dict(values.get(CONF_CONTRACT) or EXAMPLE_CONTRACT))] = ObjectSelector()
    return vol.Schema(fields)


class PsvTariffConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        placeholders = {"error": ""}
        if user_input is not None:
            try:
                contract = check_contract(self.hass, user_input[CONF_CONTRACT])
            except ContractError as err:
                errors[CONF_CONTRACT] = "invalid_contract"
                placeholders["error"] = str(err)
            else:
                return self.async_create_entry(title=contract.name or "PSV Tariff", data={},
                                               options=dict(user_input))
        return self.async_show_form(step_id="user", errors=errors, description_placeholders=placeholders,
                                    data_schema=_schema(user_input or {}, with_year=True))

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlowWithReload:
        return PsvTariffOptionsFlow()


class PsvTariffOptionsFlow(OptionsFlowWithReload):
    """Change the gas sensor, the conversion or the contract (the counters: action set_counters)."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        placeholders = {"error": ""}
        if user_input is not None:
            try:
                check_contract(self.hass, user_input[CONF_CONTRACT])
            except ContractError as err:
                errors[CONF_CONTRACT] = "invalid_contract"
                placeholders["error"] = str(err)
            else:
                return self.async_create_entry(data={**self.config_entry.options, **user_input})
        current = {**self.config_entry.options, **(user_input or {})}
        return self.async_show_form(step_id="init", errors=errors, description_placeholders=placeholders,
                                    data_schema=_schema(current, with_year=False))
