"""Coordinator: PSV prices from GME, gas readings, and the month's bill."""
from __future__ import annotations

import logging
from calendar import monthrange
from collections.abc import Mapping
from datetime import date, datetime, timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.exceptions import TemplateError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_track_state_change_event, async_track_time_change
from homeassistant.helpers.storage import Store
from homeassistant.helpers.template import Template
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import (CONF_CONTRACT, CONF_CORRECTION_FACTOR, CONF_GAS_SENSOR, CONF_KWH_PER_SMC, CONF_SMC_YEAR,
                    DAY_AHEAD_HOUR, DEFAULT_CORRECTION_FACTOR, DEFAULT_KWH_PER_SMC, DOMAIN, STORAGE_VERSION,
                    UPDATE_INTERVAL)
from .contract import Contract, ContractError, bill, parse_contract, price_now, variables
from .gme import ROME, GmeError, GmeWebClient, day_prices
from .meter import GasMeter, month_average, smc_per_unit

_LOGGER = logging.getLogger(__name__)
SESSION_LEAD = timedelta(days=7)  # the product of a gas day is traded in the days before it


class TemplateRenderer:
    """Render contract values with Home Assistant templates, caching the compiled templates."""

    def __init__(self, hass: HomeAssistant) -> None:
        self._hass = hass
        self._templates: dict[str, Template] = {}

    def __call__(self, value: Any, values: Mapping[str, Any]) -> float:
        if isinstance(value, (int, float)):
            return float(value)
        template = self._templates.get(value)
        if template is None:
            template = self._templates[value] = Template(value, self._hass)
        try:
            return float(template.async_render(dict(values), parse_result=False))
        except (TemplateError, ValueError, TypeError) as err:
            raise ContractError(f"{value}: {err}") from err


def check_contract(hass: HomeAssistant, data: Any) -> Contract:
    """Parse a contract and render every value once with sample variables."""
    contract = parse_contract(data)
    render = TemplateRenderer(hass)
    today = dt_util.now(ROME).date()
    for year, month in {(today.year, today.month), *(tuple(map(int, key.split("-"))) for key in contract.months)}:
        bill(contract, render, year=year, month=month, days_in_month=monthrange(year, month)[1], smc=100.0,
             smc_year=500.0, psv=40.0, psv_days=10)
    return contract


class PsvTariffCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Keeps the PSV prices and the month's accounting up to date."""

    config_entry: ConfigEntry

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(hass, _LOGGER, config_entry=entry, name=DOMAIN, update_interval=UPDATE_INTERVAL)
        options = {**entry.data, **entry.options}
        self.gas_sensor: str = options[CONF_GAS_SENSOR]
        self.correction_factor = float(options.get(CONF_CORRECTION_FACTOR, DEFAULT_CORRECTION_FACTOR))
        self.kwh_per_smc = float(options.get(CONF_KWH_PER_SMC, DEFAULT_KWH_PER_SMC))
        self._initial_smc_year = float(options.get(CONF_SMC_YEAR, 0.0))
        self.render = TemplateRenderer(hass)
        self.contract = parse_contract(options[CONF_CONTRACT])
        self.client = GmeWebClient(async_get_clientsession(hass), hass.async_add_executor_job)
        self.prices: dict[date, float] = {}
        self.meter: GasMeter | None = None
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}")
        self._fetched: date | None = None
        self._has_tomorrow = False

    async def async_setup(self) -> None:
        """Restore the month state and start listening to the gas sensor and the clock."""
        stored = await self._store.async_load()
        self.meter = GasMeter(stored, dt_util.now())
        if stored is None:
            self.meter.set_month(smc=await self._month_from_statistics(), smc_year=self._initial_smc_year)
            state = self.hass.states.get(self.gas_sensor)
            if state is not None:
                try:
                    self.meter.state["last_value"] = float(state.state)
                except ValueError:
                    pass
            self._save()
        entry = self.config_entry
        entry.async_on_unload(async_track_state_change_event(self.hass, [self.gas_sensor], self._on_gas))
        entry.async_on_unload(async_track_time_change(self.hass, self._on_hour, minute=0, second=5))

    async def _month_from_statistics(self) -> float:
        """Smc of the month so far from the recorder statistics of the gas sensor (first setup)."""
        try:
            from homeassistant.components.recorder import get_instance
            from homeassistant.components.recorder.statistics import statistic_during_period
        except ImportError:
            return 0.0
        state = self.hass.states.get(self.gas_sensor)
        factor = smc_per_unit(state.attributes.get("unit_of_measurement") if state else None,
                              correction_factor=self.correction_factor, kwh_per_smc=self.kwh_per_smc)
        if factor is None or "recorder" not in self.hass.config.components:
            return 0.0
        now = dt_util.now(ROME)
        start = datetime(now.year, now.month, 1, tzinfo=ROME)
        try:
            result = await get_instance(self.hass).async_add_executor_job(
                statistic_during_period, self.hass, start, None, self.gas_sensor, {"change"}, None)
        except Exception as err:  # noqa: BLE001 - the backfill is best effort
            _LOGGER.debug("No statistics for %s: %s", self.gas_sensor, err)
            return 0.0
        return max(0.0, float(result.get("change") or 0.0)) * factor

    # --- prices -------------------------------------------------------------------------------

    async def _async_update_data(self) -> dict[str, Any]:
        now = dt_util.now(ROME)
        stale = self._fetched != now.date() or (now.hour >= DAY_AHEAD_HOUR and not self._has_tomorrow)
        if stale and await self._fetch_prices(now):
            self._fetched = now.date()
        return self._compute()

    async def async_shutdown(self) -> None:
        """Write the month state before unloading."""
        await super().async_shutdown()
        if self.meter is not None:
            await self._store.async_save(self.meter.state)

    async def _fetch_prices(self, now: datetime) -> bool:
        """Download the sessions that traded this month's gas days (and last month's early on)."""
        first = date(now.year, now.month, 1)
        if now.day <= 2:  # the closed month must be complete for its final bill
            first = (first - timedelta(days=1)).replace(day=1)
        try:
            prices = day_prices(await self.client.fetch(first - SESSION_LEAD, now.date()))
        except (GmeError, TimeoutError, OSError) as err:
            if not self.prices:
                raise UpdateFailed(f"GME prices not available: {err}") from err
            _LOGGER.warning("GME prices not updated, keeping the last ones: %s", err)
            return False
        self.prices = {day: price for day, price in {**self.prices, **prices}.items() if day >= first}
        self._has_tomorrow = now.date() + timedelta(days=1) in self.prices
        return True

    async def async_month_prices(self, year: int, month: int) -> tuple[float | None, int]:
        """PSV average of a month, downloading it when it is not complete in memory."""
        average, days = month_average(self.prices, year, month)
        if days < monthrange(year, month)[1]:
            first = date(year, month, 1)
            last = date(year, month, monthrange(year, month)[1])
            today = dt_util.now(ROME).date()
            results = await self.client.fetch(first - SESSION_LEAD, min(last, today))
            average, days = month_average(day_prices(results), year, month)
        return average, days

    # --- gas ----------------------------------------------------------------------------------

    @callback
    def _on_gas(self, event: Event[EventStateChangedData]) -> None:
        state = event.data["new_state"]
        if self.meter is None or state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            return
        try:
            value = float(state.state)
        except ValueError:
            return
        factor = smc_per_unit(state.attributes.get("unit_of_measurement"),
                              correction_factor=self.correction_factor, kwh_per_smc=self.kwh_per_smc)
        if factor is None:
            _LOGGER.warning("%s has no gas volume or energy unit", self.gas_sensor)
            return
        self._rollover_if_needed(state.last_updated)
        if self.meter.reading(value, factor):
            self._save()
            self.async_set_updated_data(self._compute())

    @callback
    def _on_hour(self, now: datetime) -> None:
        if self.meter is None:
            return
        self._rollover_if_needed(now)
        self.async_set_updated_data(self._compute())

    def _rollover_if_needed(self, moment: datetime) -> None:
        assert self.meter is not None
        if self.meter.needs_rollover(moment):
            self.meter.rollover(moment)
            self._save()

    def _save(self) -> None:
        assert self.meter is not None
        self._store.async_delay_save(lambda: self.meter.state, 30)

    @callback
    def async_set_counters(self, smc_month: float | None, smc_year: float | None) -> None:
        """Correct the Smc of the month or of the year before it (from the real meter or an invoice)."""
        assert self.meter is not None
        self.meter.set_month(smc_month, smc_year)
        self._save()
        self.async_set_updated_data(self._compute())

    # --- bill -----------------------------------------------------------------------------------

    def _bill(self, month: Mapping[str, Any], *, fraction: float) -> dict[str, Any] | None:
        year, number = month["year"], month["month"]
        psv, days = month_average(self.prices, year, number)
        if psv is None:
            stored = month.get("psv")  # a closed month keeps its average when the prices are pruned
            if stored is None:
                return None
            psv, days = stored, month.get("psv_days", 0)
        return bill(self.contract, self.render, year=year, month=number, days_in_month=monthrange(year, number)[1],
                    smc=month["smc"], smc_year=month["smc_year"], psv=psv, psv_days=days, month_fraction=fraction)

    def _compute(self) -> dict[str, Any]:
        now = dt_util.now(ROME)
        psv_month, psv_days = month_average(self.prices, now.year, now.month)
        data: dict[str, Any] = {"psv": self.prices.get(now.date()), "psv_month": psv_month, "psv_days": psv_days,
                                "price": None, "price_per_kwh": None, "bill": None, "previous": None,
                                "smc_month": None, "smc_year": None,
                                "month_start": datetime(now.year, now.month, 1, tzinfo=ROME),
                                "year_start": datetime(now.year, 1, 1, tzinfo=ROME)}
        if self.meter is None:
            return data
        current = self.meter.current
        data["smc_month"] = round(current["smc"], 3)
        data["smc_year"] = round(current["smc_year"] + current["smc"], 3)
        previous = self.meter.previous
        if previous is not None:
            psv, days = month_average(self.prices, previous["year"], previous["month"])
            if psv is not None:
                previous["psv"], previous["psv_days"] = psv, days
        try:
            start = datetime(now.year, now.month, 1, tzinfo=ROME)
            elapsed = (now - start).total_seconds() / (monthrange(now.year, now.month)[1] * 86400)
            data["bill"] = self._bill(current, fraction=min(1.0, max(0.0, elapsed)))
            if previous is not None:
                closed = self._bill(previous, fraction=1.0)
                if closed is not None:
                    data["previous"] = {"year": previous["year"], "month": previous["month"], **closed}
            if psv_month is not None:
                values = variables(self.contract, self.render, year=now.year, month=now.month,
                                   days_in_month=monthrange(now.year, now.month)[1], psv=psv_month,
                                   psv_days=psv_days, smc_month=current["smc"], smc_year=current["smc_year"])
                data["price"] = price_now(self.contract, self.render, values)
                data["price_per_kwh"] = data["price"] / self.kwh_per_smc
        except ContractError as err:
            _LOGGER.error("Contract template error: %s", err)
        return data

    async def async_calculate_bill(self, year: int, month: int, smc: float, smc_year: float) -> dict[str, Any]:
        """Bill of a month from its Smc (for checking the contract against an invoice)."""
        psv, days = await self.async_month_prices(year, month)
        if psv is None:
            raise GmeError(f"no PSV prices for {year}-{month:02d}")
        return bill(self.contract, self.render, year=year, month=month, days_in_month=monthrange(year, month)[1],
                    smc=smc, smc_year=smc_year, psv=psv, psv_days=days)
