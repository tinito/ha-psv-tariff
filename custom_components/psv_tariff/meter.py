"""Month accounting: Smc of the month and of the year, PSV averages, sensor unit conversion.

Pure code (no Home Assistant): the state is a plain dict that the integration stores with
`homeassistant.helpers.storage.Store`.
"""
from __future__ import annotations

from collections.abc import Mapping
from datetime import date, datetime
from statistics import fmean
from typing import Any

from .gme import ROME

MAX_DELTA_SMC = 50.0   # a larger jump between two readings is treated as a glitch
VOLUME_UNITS = {"m³": 1.0, "L": 0.001, "ft³": 0.0283168, "CCF": 2.83168}
ENERGY_UNITS = {"kWh": 1.0, "Wh": 0.001, "MWh": 1000.0, "GJ": 277.778, "MJ": 0.277778}


def smc_per_unit(unit: str | None, *, correction_factor: float, kwh_per_smc: float) -> float | None:
    """Smc for one unit of the gas sensor: volumes times the correction factor C, energy by kWh/Smc."""
    if unit in VOLUME_UNITS:
        return VOLUME_UNITS[unit] * correction_factor
    if unit in ENERGY_UNITS:
        return ENERGY_UNITS[unit] / kwh_per_smc
    return None


def month_average(prices: Mapping[date, float], year: int, month: int) -> tuple[float | None, int]:
    """Arithmetic mean of the gas day prices of a month so far, and how many days it has."""
    values = [price for day, price in prices.items() if (day.year, day.month) == (year, month)]
    return (fmean(values) if values else None), len(values)


def new_month(year: int, month: int, smc_year: float) -> dict[str, Any]:
    return {"year": year, "month": month, "smc": 0.0, "smc_year": smc_year}


class GasMeter:
    """Accumulates the Smc of the current month from the readings of a cumulative gas sensor."""

    def __init__(self, state: dict[str, Any] | None, now: datetime) -> None:
        self.state = state or {}
        self.state.setdefault("last_value", None)
        self.state.setdefault("previous", None)
        if "current" not in self.state:
            local = now.astimezone(ROME)
            self.state["current"] = new_month(local.year, local.month, 0.0)

    @property
    def current(self) -> dict[str, Any]:
        return self.state["current"]

    @property
    def previous(self) -> dict[str, Any] | None:
        return self.state.get("previous")

    def reading(self, value: float, factor: float) -> float:
        """Record a new reading (sensor unit) of the gas sensor; return the Smc accounted."""
        last = self.state["last_value"]
        self.state["last_value"] = value
        if last is None:
            return 0.0
        smc = (value - last) * factor
        if smc <= 0 or smc > MAX_DELTA_SMC:
            return 0.0  # counter reset, went back, or glitch
        self.current["smc"] += smc
        return smc

    def needs_rollover(self, now: datetime) -> bool:
        local = now.astimezone(ROME)
        return (local.year, local.month) != (self.current["year"], self.current["month"])

    def rollover(self, now: datetime) -> None:
        """Start the month of `now`; the closed month becomes `previous`."""
        local = now.astimezone(ROME)
        closed = self.current
        smc_year = 0.0 if local.year != closed["year"] else closed["smc_year"] + closed["smc"]
        self.state["previous"] = dict(closed)
        self.state["current"] = new_month(local.year, local.month, smc_year)

    def set_month(self, smc: float | None = None, smc_year: float | None = None) -> None:
        """Correct the counters of the current month (setup, or a reading of the real meter)."""
        if smc is not None:
            self.current["smc"] = max(0.0, float(smc))
        if smc_year is not None:
            self.current["smc_year"] = max(0.0, float(smc_year))
