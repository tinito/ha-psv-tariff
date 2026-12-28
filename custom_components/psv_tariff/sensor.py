"""Sensors: price now, month cost and gas, year gas, previous month, PSV."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (SensorDeviceClass, SensorEntity, SensorEntityDescription,
                                             SensorStateClass)
from homeassistant.const import UnitOfVolume
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import PsvTariffConfigEntry
from .const import DOMAIN
from .coordinator import PsvTariffCoordinator
from .gme import SOURCE_NAME

PSV_UNIT = "EUR/MWh"
PRICE_UNIT = f"EUR/{UnitOfVolume.CUBIC_METERS}"


@dataclass(frozen=True, kw_only=True)
class PsvTariffSensorDescription(SensorEntityDescription):
    value: Callable[[dict[str, Any]], Any]
    attributes: Callable[[dict[str, Any]], dict[str, Any] | None] = lambda data: None
    reset: str | None = None      # "month_start" or "year_start": state_class total that restarts
    always_available: bool = False


def _breakdown(bill: dict[str, Any] | None) -> dict[str, Any] | None:
    if not bill:
        return None
    keys = ("smc", "smc_year", "psv", "psv_days", "per_smc", "per_month", "excise", "regional_surcharge",
            "taxable", "vat")
    return {key: bill[key] for key in keys if key in bill}


SENSORS: tuple[PsvTariffSensorDescription, ...] = (
    PsvTariffSensorDescription(
        key="price", translation_key="price", native_unit_of_measurement=PRICE_UNIT,
        state_class=SensorStateClass.MEASUREMENT, suggested_display_precision=4,
        value=lambda data: data.get("price"),
        attributes=lambda data: {"per_kwh": None if data.get("price_per_kwh") is None
                                 else round(data["price_per_kwh"], 5)}),
    PsvTariffSensorDescription(
        key="month_cost", translation_key="month_cost", native_unit_of_measurement="EUR",
        device_class=SensorDeviceClass.MONETARY, state_class=SensorStateClass.TOTAL,
        suggested_display_precision=2, reset="month_start", always_available=True,
        value=lambda data: (data.get("bill") or {}).get("total"), attributes=lambda data: _breakdown(data.get("bill"))),
    PsvTariffSensorDescription(
        key="month_gas", translation_key="month_gas", native_unit_of_measurement=UnitOfVolume.CUBIC_METERS,
        device_class=SensorDeviceClass.GAS, state_class=SensorStateClass.TOTAL, suggested_display_precision=2,
        reset="month_start", always_available=True, value=lambda data: data.get("smc_month")),
    PsvTariffSensorDescription(
        key="year_gas", translation_key="year_gas", native_unit_of_measurement=UnitOfVolume.CUBIC_METERS,
        device_class=SensorDeviceClass.GAS, state_class=SensorStateClass.TOTAL, suggested_display_precision=1,
        reset="year_start", always_available=True, value=lambda data: data.get("smc_year")),
    PsvTariffSensorDescription(
        key="previous_month_cost", translation_key="previous_month_cost", native_unit_of_measurement="EUR",
        device_class=SensorDeviceClass.MONETARY, suggested_display_precision=2, always_available=True,
        value=lambda data: (data.get("previous") or {}).get("total"),
        attributes=lambda data: (None if not data.get("previous") else {
            "month": f"{data['previous']['year']}-{data['previous']['month']:02d}",
            **(_breakdown(data["previous"]) or {})})),
    PsvTariffSensorDescription(
        key="psv", translation_key="psv", native_unit_of_measurement=PSV_UNIT,
        state_class=SensorStateClass.MEASUREMENT, suggested_display_precision=2,
        value=lambda data: None if data.get("psv") is None else round(data["psv"], 3)),
    PsvTariffSensorDescription(
        key="psv_month", translation_key="psv_month", native_unit_of_measurement=PSV_UNIT,
        state_class=SensorStateClass.MEASUREMENT, suggested_display_precision=2,
        value=lambda data: None if data.get("psv_month") is None else round(data["psv_month"], 3),
        attributes=lambda data: {"days": data.get("psv_days")}),
)


async def async_setup_entry(hass: HomeAssistant, entry: PsvTariffConfigEntry,
                            async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    async_add_entities(PsvTariffSensor(entry.runtime_data, description) for description in SENSORS)


class PsvTariffSensor(CoordinatorEntity[PsvTariffCoordinator], SensorEntity):
    _attr_has_entity_name = True
    _attr_attribution = f"PSV day-ahead (MGP-GAS): {SOURCE_NAME}"
    entity_description: PsvTariffSensorDescription

    def __init__(self, coordinator: PsvTariffCoordinator, description: PsvTariffSensorDescription) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        entry = coordinator.config_entry
        self._attr_unique_id = f"{entry.entry_id}_{description.key}"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, entry.entry_id)}, name=entry.title,
                                            entry_type=DeviceEntryType.SERVICE, manufacturer="GME / ARERA")

    @property
    def available(self) -> bool:
        if self.entity_description.always_available:
            return self.coordinator.data is not None
        return super().available

    @property
    def native_value(self) -> Any:
        return self.entity_description.value(self.coordinator.data or {})

    @property
    def last_reset(self) -> datetime | None:
        if self.entity_description.reset is None:
            return None
        return (self.coordinator.data or {}).get(self.entity_description.reset)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        return self.entity_description.attributes(self.coordinator.data or {})
