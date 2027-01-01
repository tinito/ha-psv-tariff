"""Gas contract described in YAML, and the bill computed from it.

A contract has components in EUR/Smc and in EUR/month, before taxes. The excise duty, the
regional surcharge and VAT are applied by the integration from the Smc of the calendar year.

    name: ELIT StartMyHome (gas)
    vars:
      pingr: "{{ psv * 10.875 / 1000 }}"     # monthly PSV, EUR/MWh -> EUR/Smc
      pcs: "{{ pingr * 0.0218 }}"
      ccr: {2026-07: 0.03151, 2026-10: 0.025212}
    per_smc:
      sale: "{{ pingr + 0.09 + pcs + 0.007946 + ccr - 0.0125 }}"
      network: 0.2797
    per_month:
      sale: 5.50
      network: 3.97
    excise: national
    regional_surcharge: 0
    vat: domestic
    months:
      2026-11: {pingr: 0.979113, pcs: 0.021378}

Values are numbers or Home Assistant templates. A var can also be a mapping of months to values,
each in force from its month on (a value that changes every quarter); `months` replaces vars for
one month only (the values printed on an invoice). A var can use other vars: they are evaluated
after the vars they name, whatever their order (Home Assistant stores the contract with its keys
sorted), and a cycle is an error.

Template variables:
    psv                 monthly average of the PSV day-ahead price so far (EUR/MWh)
    psv_days            gas days in that average
    smc_month           Smc of the month so far
    smc_year            Smc of the calendar year before this month
    year, month, days_in_month

Taxes:
    excise              "national" (brackets of the civil uses), a number (EUR/Smc) or a list of
                        brackets [{up_to: 120, rate: 0.044}, ..., {up_to: null, rate: 0.186}]
                        on the Smc of the calendar year
    regional_surcharge  same forms, default 0
    vat                 "domestic" (10% on the first 480 Smc of the year, 22% after), a fraction,
                        or {reduced: 0.10, standard: 0.22, reduced_smc: 480}
"""
from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import date
from typing import Any

Renderer = Callable[[Any, Mapping[str, Any]], float]

# Excise on natural gas for civil uses (D.Lgs. 504/1995, Annex I), EUR/Smc by yearly Smc
NATIONAL_EXCISE: tuple[tuple[float | None, float], ...] = (
    (120, 0.044), (480, 0.175), (1560, 0.170), (None, 0.186))
DOMESTIC_VAT = {"reduced": 0.10, "standard": 0.22, "reduced_smc": 480.0}
KEYS = {"name", "vars", "per_smc", "per_month", "excise", "regional_surcharge", "vat", "months"}
MONTH = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
IDENTIFIER = re.compile(r"(?<![\w.])[A-Za-z_]\w*")

Brackets = tuple[tuple[float | None, float], ...]


class ContractError(ValueError):
    """The contract YAML is not valid."""


@dataclass
class Contract:
    per_smc: dict[str, Any]
    per_month: dict[str, Any]
    excise: Brackets
    regional: Brackets
    vat: dict[str, float]
    name: str = ""
    vars: dict[str, Any] = field(default_factory=dict)      # value, or {month: value} in force from month
    months: dict[str, dict[str, Any]] = field(default_factory=dict)


def _is_value(value: Any) -> bool:
    return isinstance(value, (int, float, str)) and not isinstance(value, bool)


def _month_key(key: Any, where: str) -> str:
    text = key.strftime("%Y-%m") if isinstance(key, date) else str(key)
    if not MONTH.match(text):
        raise ContractError(f"{where}: {key} is not a month (YYYY-MM)")
    return text


def _brackets(value: Any, where: str) -> Brackets:
    if value == "national":
        return NATIONAL_EXCISE
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return ((None, float(value)),)
    if not isinstance(value, list) or not value:
        raise ContractError(f'{where} must be "national", a number or a list of brackets')
    brackets: list[tuple[float | None, float]] = []
    for item in value:
        if not isinstance(item, Mapping) or "rate" not in item or not set(item) <= {"up_to", "rate"}:
            raise ContractError(f"{where}: each bracket is {{up_to: Smc or null, rate: EUR/Smc}}")
        up_to = item.get("up_to")
        brackets.append((None if up_to is None else float(up_to), float(item["rate"])))
    limits = [b[0] for b in brackets]
    if limits[-1] is not None or None in limits[:-1] or limits[:-1] != sorted(limits[:-1]):
        raise ContractError(f"{where}: brackets go up in order and the last has up_to: null")
    return tuple(brackets)


def _vat(value: Any) -> dict[str, float]:
    if value in (None, "domestic"):
        return dict(DOMESTIC_VAT)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if not 0 <= value < 1:
            raise ContractError("vat must be a fraction, for example 0.22")
        return {"reduced": float(value), "standard": float(value), "reduced_smc": 0.0}
    if isinstance(value, Mapping) and set(value) <= set(DOMESTIC_VAT):
        vat = {**DOMESTIC_VAT, **{k: float(v) for k, v in value.items()}}
        if not (0 <= vat["reduced"] < 1 and 0 <= vat["standard"] < 1):
            raise ContractError("vat rates must be fractions, for example 0.22")
        return vat
    raise ContractError('vat must be "domestic", a fraction or {reduced, standard, reduced_smc}')


def parse_contract(data: Any) -> Contract:
    """Validate the YAML mapping of a contract."""
    if not isinstance(data, Mapping):
        raise ContractError("the contract must be a YAML mapping")
    unknown = set(data) - KEYS
    if unknown:
        raise ContractError(f"unknown keys: {', '.join(sorted(map(str, unknown)))}")
    per_smc, per_month = data.get("per_smc") or {}, data.get("per_month") or {}
    for key, section in (("per_smc", per_smc), ("per_month", per_month)):
        if not isinstance(section, Mapping):
            raise ContractError(f"{key} must be a mapping of name: number or template")
        for name, value in section.items():
            if not _is_value(value):
                raise ContractError(f"{key}.{name} must be a number or a template")
    if not per_smc:
        raise ContractError("per_smc needs at least one component")
    contract_vars: dict[str, Any] = {}
    raw_vars = data.get("vars") or {}
    if not isinstance(raw_vars, Mapping):
        raise ContractError("vars must be a mapping")
    for name, value in raw_vars.items():
        if isinstance(value, Mapping):
            if not value or not all(_is_value(v) for v in value.values()):
                raise ContractError(f"vars.{name}: each month needs a number or a template")
            contract_vars[str(name)] = dict(sorted((_month_key(k, f"vars.{name}"), v) for k, v in value.items()))
        elif _is_value(value):
            contract_vars[str(name)] = value
        else:
            raise ContractError(f"vars.{name} must be a number, a template or a mapping of months")
    months: dict[str, dict[str, Any]] = {}
    raw_months = data.get("months") or {}
    if not isinstance(raw_months, Mapping):
        raise ContractError("months must be a mapping of YYYY-MM: {var: value}")
    for key, values in raw_months.items():
        month = _month_key(key, "months")
        if not isinstance(values, Mapping) or not all(_is_value(v) for v in values.values()):
            raise ContractError(f"months.{month} must be a mapping of var: number or template")
        months[month] = {str(k): v for k, v in values.items()}
    return Contract(per_smc=dict(per_smc), per_month=dict(per_month),
                    excise=_brackets(data.get("excise", "national"), "excise"),
                    regional=_brackets(data.get("regional_surcharge", 0), "regional_surcharge"),
                    vat=_vat(data.get("vat")), name=str(data.get("name", "")), vars=contract_vars,
                    months=months)


def month_key(year: int, month: int) -> str:
    return f"{year:04d}-{month:02d}"


def _identifiers(value: Any) -> set[str]:
    """Names a template value uses (attribute names after a dot excluded)."""
    return set(IDENTIFIER.findall(value)) if isinstance(value, str) else set()


def evaluation_order(values: Mapping[str, Any]) -> list[str]:
    """Var names ordered so that each comes after the vars its template uses.

    Vars that do not depend on each other keep their order. A var naming itself is left to the
    renderer (it is undefined there); a cycle between vars raises ContractError.
    """
    uses = {name: sorted(_identifiers(value) & (values.keys() - {name})) for name, value in values.items()}
    order: list[str] = []
    state: dict[str, str] = {}

    def visit(name: str, path: tuple[str, ...]) -> None:
        if state.get(name) == "done":
            return
        if state.get(name) == "visiting":
            cycle = path[path.index(name):] + (name,)
            raise ContractError(f"vars depend on each other: {' -> '.join(cycle)}")
        state[name] = "visiting"
        for other in uses[name]:
            visit(other, path + (name,))
        state[name] = "done"
        order.append(name)

    for name in values:
        visit(name, ())
    return order


def variables(contract: Contract, render: Renderer, *, year: int, month: int, days_in_month: int,
              psv: float, psv_days: int, smc_month: float, smc_year: float) -> dict[str, Any]:
    """Template variables of a month, with the contract's vars resolved for it."""
    key = month_key(year, month)
    result: dict[str, Any] = {"psv": psv, "psv_days": psv_days, "smc_month": smc_month, "smc_year": smc_year,
                              "year": year, "month": month, "days_in_month": days_in_month}
    overrides = contract.months.get(key, {})
    values: dict[str, Any] = {}
    for name in list(contract.vars) + [n for n in overrides if n not in contract.vars]:
        if name in overrides:
            value = overrides[name]
        else:
            value = contract.vars[name]
            if isinstance(value, dict):
                in_force = [v for start, v in sorted(value.items()) if start <= key]
                if not in_force:
                    raise ContractError(f"vars.{name} has no value for {key}")
                value = in_force[-1]
        values[name] = value
    for name in evaluation_order(values):
        result[name] = render(values[name], result)
    return result


def bracket_cost(brackets: Brackets, before: float, smc: float) -> float:
    """Cost of `smc` on brackets of the yearly Smc, starting from `before` Smc."""
    cost, low, position, end = 0.0, 0.0, before, before + smc
    for up_to, rate in brackets:
        high = float("inf") if up_to is None else up_to
        part = max(0.0, min(end, high) - max(position, low))
        cost += part * rate
        low = high
    return cost


def bracket_rate(brackets: Brackets, position: float) -> float:
    """Rate of the next Smc after `position` Smc of the year."""
    for up_to, rate in brackets:
        if up_to is None or position < up_to:
            return rate
    return brackets[-1][1]


def reduced_share(vat: Mapping[str, float], before: float, smc: float) -> float:
    """Share of the month taxed at the reduced VAT rate: its Smc within the yearly threshold."""
    limit = vat["reduced_smc"]
    if smc <= 0:
        return 1.0 if before < limit else 0.0
    return max(0.0, min(smc, limit - before)) / smc


def rates(contract: Contract, render: Renderer, values: Mapping[str, Any]) -> dict[str, float]:
    """EUR/Smc of each per_smc component."""
    return {name: float(render(value, values)) for name, value in contract.per_smc.items()}


def monthly_fees(contract: Contract, render: Renderer, values: Mapping[str, Any]) -> dict[str, float]:
    """EUR/month of each per_month component."""
    return {name: float(render(value, values)) for name, value in contract.per_month.items()}


def price_now(contract: Contract, render: Renderer, values: Mapping[str, Any]) -> float:
    """EUR/Smc of the next Smc, taxes included (fixed fees excluded)."""
    position = values["smc_year"] + values["smc_month"]
    net = (sum(rates(contract, render, values).values()) + bracket_rate(contract.excise, position)
           + bracket_rate(contract.regional, position))
    vat = contract.vat["reduced"] if position < contract.vat["reduced_smc"] else contract.vat["standard"]
    return net * (1 + vat)


def bill(contract: Contract, render: Renderer, *, year: int, month: int, days_in_month: int, smc: float,
         smc_year: float, psv: float, psv_days: int, month_fraction: float = 1.0) -> dict[str, Any]:
    """Bill of a month (EUR): `smc` of the month, `smc_year` of the year before it.

    `month_fraction` scales the monthly fees (the share of the month elapsed, 1 for a closed month).
    """
    values = variables(contract, render, year=year, month=month, days_in_month=days_in_month, psv=psv,
                       psv_days=psv_days, smc_month=smc, smc_year=smc_year)
    gas = {name: smc * rate for name, rate in rates(contract, render, values).items()}
    fees = {name: fee * month_fraction for name, fee in monthly_fees(contract, render, values).items()}
    excise = bracket_cost(contract.excise, smc_year, smc)
    regional = bracket_cost(contract.regional, smc_year, smc)
    taxable = sum(gas.values()) + sum(fees.values()) + excise + regional
    share = reduced_share(contract.vat, smc_year, smc)
    vat = taxable * (share * contract.vat["reduced"] + (1 - share) * contract.vat["standard"])
    return {"smc": round(smc, 3), "smc_year": round(smc_year, 3), "psv": round(psv, 3), "psv_days": psv_days,
            "per_smc": {k: round(v, 4) for k, v in gas.items()},
            "per_month": {k: round(v, 4) for k, v in fees.items()},
            "excise": round(excise, 4), "regional_surcharge": round(regional, 4),
            "taxable": round(taxable, 4), "vat": round(vat, 4), "total": round(taxable + vat, 4)}
