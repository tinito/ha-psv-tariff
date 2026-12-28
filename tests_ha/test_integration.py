from datetime import date, datetime, timedelta
from unittest.mock import patch

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

from custom_components.psv_tariff.const import (CONF_CONTRACT, CONF_CORRECTION_FACTOR, CONF_GAS_SENSOR,
                                                CONF_KWH_PER_SMC, CONF_SMC_YEAR, DOMAIN)
from custom_components.psv_tariff.gme import ROME, SessionResult

CONTRACT = {"name": "Test gas", "vars": {"index": "{{ psv / 100 }}"},
            "per_smc": {"sale": "{{ index }}", "network": 0.25}, "per_month": {"fixed": 10},
            "excise": "national", "vat": "domestic"}
OPTIONS = {CONF_GAS_SENSOR: "sensor.boiler_gas", CONF_CORRECTION_FACTOR: 1.0, CONF_KWH_PER_SMC: 10.0,
           CONF_SMC_YEAR: 1000, CONF_CONTRACT: CONTRACT}


async def _fake_fetch(self, start, end):
    results, day = [], start
    while day <= end + timedelta(days=1):
        results.append(SessionResult(day - timedelta(days=1), day, 80.0, 80.0, 100.0))
        day += timedelta(days=1)
    return results


@pytest.fixture
def gme():
    with patch("custom_components.psv_tariff.gme.GmeWebClient.fetch", _fake_fetch):
        yield


def _entity(hass, key):
    registry = er.async_get(hass)
    entry = next(e for e in registry.entities.values() if e.unique_id.endswith(f"_{key}") and e.platform == DOMAIN)
    return hass.states.get(entry.entity_id)


async def _setup(hass, freezer, value="1000"):
    freezer.move_to(datetime(2026, 12, 16, 12, 0, tzinfo=ROME))
    hass.states.async_set("sensor.boiler_gas", value, {"unit_of_measurement": "kWh", "device_class": "energy"})
    entry = MockConfigEntry(domain=DOMAIN, data={}, options=OPTIONS, title="Test gas")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def test_config_flow(hass: HomeAssistant, gme):
    hass.states.async_set("sensor.boiler_gas", "10", {"unit_of_measurement": "kWh", "device_class": "energy"})
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    assert result["type"] is FlowResultType.FORM
    bad = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**OPTIONS, CONF_CONTRACT: {"per_smc": {}}})
    assert bad["errors"] == {CONF_CONTRACT: "invalid_contract"}
    result = await hass.config_entries.flow.async_configure(bad["flow_id"], OPTIONS)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Test gas"


async def test_readings_cost_and_services(hass: HomeAssistant, gme, freezer: FrozenDateTimeFactory):
    entry = await _setup(hass, freezer)
    assert float(_entity(hass, "psv").state) == 80.0
    assert float(_entity(hass, "psv_month").state) == 80.0
    hass.states.async_set("sensor.boiler_gas", "1100", {"unit_of_measurement": "kWh"})   # 10 Smc
    await hass.async_block_till_done()
    assert float(_entity(hass, "month_gas").state) == pytest.approx(10)
    assert float(_entity(hass, "year_gas").state) == pytest.approx(1010)
    cost = _entity(hass, "month_cost")
    elapsed = (15.5 * 86400) / (31 * 86400)
    expected = (10 * (0.8 + 0.25 + 0.17) + 10 * elapsed) * 1.22
    assert float(cost.state) == pytest.approx(expected, abs=0.01)
    assert cost.attributes["last_reset"].startswith("2026-12-01T00:00:00")
    price = float(_entity(hass, "price").state)
    assert price == pytest.approx((0.8 + 0.25 + 0.17) * 1.22)

    response = await hass.services.async_call(DOMAIN, "calculate_bill", {"month": "2026-11", "smc": 100,
                                              "smc_year": 1500, "expected_total": 200},
                                              blocking=True, return_response=True)
    assert response["total"] == pytest.approx((100 * 1.05 + 60 * 0.17 + 40 * 0.186 + 10) * 1.22, abs=0.01)
    assert "difference" in response

    await hass.services.async_call(DOMAIN, "set_counters", {"smc_month": 50, "smc_year": 400}, blocking=True)
    assert float(_entity(hass, "year_gas").state) == pytest.approx(450)
    assert float(_entity(hass, "price").state) == pytest.approx((0.8 + 0.25 + 0.175) * 1.10)
    await hass.config_entries.async_unload(entry.entry_id)


async def test_month_rollover(hass: HomeAssistant, gme, freezer: FrozenDateTimeFactory):
    await _setup(hass, freezer)
    hass.states.async_set("sensor.boiler_gas", "1200", {"unit_of_measurement": "kWh"})   # 20 Smc
    await hass.async_block_till_done()
    freezer.move_to(datetime(2027, 1, 1, 0, 0, 5, tzinfo=ROME))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    previous = _entity(hass, "previous_month_cost")
    assert previous.attributes["month"] == "2026-12"
    assert previous.attributes["smc"] == pytest.approx(20)
    assert float(previous.state) == pytest.approx((20 * (0.8 + 0.25 + 0.17) + 10) * 1.22, abs=0.01)
    assert float(_entity(hass, "month_gas").state) == 0
    assert float(_entity(hass, "year_gas").state) == 0
