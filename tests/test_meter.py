from datetime import date, datetime

import pytest

from psv_tariff_pure.gme import ROME
from psv_tariff_pure.meter import GasMeter, month_average, smc_per_unit


def test_units():
    assert smc_per_unit("m³", correction_factor=1.02, kwh_per_smc=9.45) == pytest.approx(1.02)
    assert smc_per_unit("kWh", correction_factor=1.02, kwh_per_smc=9.45) == pytest.approx(1 / 9.45)
    assert smc_per_unit("W", correction_factor=1, kwh_per_smc=9.45) is None


def test_readings_and_glitches():
    meter = GasMeter(None, datetime(2026, 12, 10, tzinfo=ROME))
    assert meter.reading(100.0, 1.0) == 0          # first reading only sets the base
    assert meter.reading(101.5, 1.0) == pytest.approx(1.5)
    assert meter.reading(90.0, 1.0) == 0           # counter went back
    assert meter.reading(190.0, 1.0) == 0          # 100 Smc at once: glitch
    assert meter.reading(190.5, 1.0) == pytest.approx(0.5)
    assert meter.current["smc"] == pytest.approx(2.0)


def test_rollover_keeps_the_year_and_restarts_in_january():
    meter = GasMeter(None, datetime(2026, 11, 30, 23, tzinfo=ROME))
    meter.set_month(smc=179, smc_year=1505)
    december = datetime(2026, 12, 1, 0, 1, tzinfo=ROME)
    assert meter.needs_rollover(december)
    meter.rollover(december)
    assert meter.previous["smc"] == 179
    assert meter.current == {"year": 2026, "month": 12, "smc": 0.0, "smc_year": 1684}
    meter.current["smc"] = 300
    meter.rollover(datetime(2027, 1, 1, 0, 1, tzinfo=ROME))
    assert meter.current["smc_year"] == 0 and meter.previous["smc"] == 300


def test_month_average():
    prices = {date(2026, 11, 30): 90.0, date(2026, 12, 1): 70.0, date(2026, 12, 2): 80.0}
    assert month_average(prices, 2026, 12) == (75.0, 2)
    assert month_average(prices, 2027, 1) == (None, 0)
