"""ELIT gas invoices of 2026 (August-November), reproduced from the values printed on them."""
from pathlib import Path

import pytest
import yaml

import json

from psv_tariff_pure.contract import (NATIONAL_EXCISE, ContractError, bill, bracket_cost, evaluation_order,
                                      parse_contract, price_now, reduced_share, variables)

EXAMPLES = Path(__file__).parent.parent / "examples"
ELIT = parse_contract(yaml.safe_load((EXAMPLES / "elit-startmyhome-gas.yaml").read_text()))

# (year, month): Smc, Smc of the year before the month, taxable and total of the month on the invoice
INVOICES = {
    "august_estimated": ((2026, 8), 9, 1408, 22.27, 27.17),
    "august_actual": ((2026, 8), 19, 1408, 34.83, None),     # from the September recalculation
    "september": ((2026, 9), 24, 1427, 44.99, None),          # invoice taxable 57.55 - recalculation 12.56
    "october": ((2026, 10), 54, 1451, 94.49, 115.28),
    "november": ((2026, 11), 179, 1505, 292.34, 356.65),
}
# monthly PSV day-ahead (EUR/MWh) from the GME site, volume-weighted by gas day
PSV = {(2026, 8): 64.505, (2026, 9): 78.858, (2026, 10): 88.242, (2026, 11): 90.279}


def _bill(render, contract, year_month, smc, smc_year):
    year, month = year_month
    return bill(contract, render, year=year, month=month, days_in_month=30, smc=smc, smc_year=smc_year,
                psv=PSV[year_month], psv_days=30)


@pytest.mark.parametrize("name", INVOICES)
def test_elit_invoice(render, name):
    year_month, smc, smc_year, taxable, total = INVOICES[name]
    result = _bill(render, ELIT, year_month, smc, smc_year)
    assert result["taxable"] == pytest.approx(taxable, abs=0.02)  # invoice lines are rounded
    if total is not None:
        assert result["total"] == pytest.approx(total, abs=0.03)


@pytest.mark.parametrize("year_month", PSV)
def test_pingr_follows_the_monthly_psv(render, year_month):
    """Without the invoice values, the index estimated from the GME PSV is within 0.3%."""
    year, month = year_month
    values = variables(ELIT, render, year=year, month=month, days_in_month=30, psv=PSV[year_month], psv_days=30,
                       smc_month=0, smc_year=0)
    estimated = PSV[year_month] * 10.875 / 1000
    assert estimated == pytest.approx(values["pingr"], rel=0.003)


def test_november_excise_crosses_a_bracket():
    assert bracket_cost(NATIONAL_EXCISE, 1505, 179) == pytest.approx(55 * 0.17 + 124 * 0.186)
    assert bracket_cost(NATIONAL_EXCISE, 0, 600) == pytest.approx(120 * 0.044 + 360 * 0.175 + 120 * 0.17)


def test_reduced_vat_on_the_first_480_smc(render):
    contract = parse_contract({"per_smc": {"gas": 1.0}, "per_month": {"fixed": 10}, "excise": 0})
    january = bill(contract, render, year=2027, month=1, days_in_month=31, smc=300, smc_year=0, psv=30, psv_days=31)
    assert january["vat"] == pytest.approx(310 * 0.10)
    february = bill(contract, render, year=2027, month=2, days_in_month=28, smc=300, smc_year=300, psv=30,
                    psv_days=28)
    assert february["vat"] == pytest.approx(310 * (0.6 * 0.10 + 0.4 * 0.22))
    assert reduced_share(contract.vat, 600, 0) == 0


def test_price_now_includes_taxes(render):
    values = variables(ELIT, render, year=2026, month=12, days_in_month=31, psv=77.0, psv_days=27,
                       smc_month=200, smc_year=1684)
    net = 77.0 * 10.875 / 1000 * 1.0218 + 0.09 + 0.007946 + 0.025212 - 0.0125 + 0.2797 + 0.186
    assert price_now(ELIT, render, values) == pytest.approx(net * 1.22)


def test_var_in_force_from_its_month(render):
    first = variables(ELIT, render, year=2026, month=9, days_in_month=30, psv=80, psv_days=1, smc_month=0, smc_year=0)
    later = variables(ELIT, render, year=2027, month=3, days_in_month=31, psv=80, psv_days=1, smc_month=0, smc_year=0)
    assert first["ccr"] == 0.03151 and later["ccr"] == 0.025212
    with pytest.raises(ContractError, match="no value"):
        variables(ELIT, render, year=2026, month=1, days_in_month=31, psv=80, psv_days=1, smc_month=0, smc_year=0)


def test_monthly_fees_scale_with_the_month(render):
    half = bill(ELIT, render, year=2026, month=12, days_in_month=31, smc=0, smc_year=1684, psv=77, psv_days=27,
                month_fraction=0.5)
    assert half["taxable"] == pytest.approx((5.50 + 3.97 + 1.50) / 2)


@pytest.mark.parametrize("data, message", [
    ({"per_smc": {}}, "at least one"),
    ({"per_smc": {"a": [1]}}, "number or a template"),
    ({"per_smc": {"a": 1}, "vat": 22}, "fraction"),
    ({"per_smc": {"a": 1}, "spread": 1}, "unknown keys"),
    ({"per_smc": {"a": 1}, "excise": [{"up_to": 100, "rate": 0.1}]}, "up_to: null"),
    ({"per_smc": {"a": 1}, "months": {"2026-13": {"a": 1}}}, "not a month"),
    ({"per_smc": {"a": 1}, "vars": {"a": {"2026-01": [1]}}}, "each month"),
])
def test_invalid_contracts(data, message):
    with pytest.raises(ContractError, match=message):
        parse_contract(data)


def test_examples_are_valid(render):
    for path in EXAMPLES.glob("*.yaml"):
        contract = parse_contract(yaml.safe_load(path.read_text()))
        result = bill(contract, render, year=2026, month=12, days_in_month=31, smc=100, smc_year=1000, psv=77,
                      psv_days=31)
        assert result["total"] > 0, path.name


def _sorted_keys(data):
    """The contract as Home Assistant loads it back from its storage: every mapping key-sorted."""
    return json.loads(json.dumps(data, sort_keys=True))


@pytest.mark.parametrize("year_month", [(2026, 12), (2027, 1), (2026, 11)])
def test_key_sorted_contract_gives_the_same_bill(render, year_month):
    data = yaml.safe_load((EXAMPLES / "elit-startmyhome-gas.yaml").read_text())
    stored = parse_contract(_sorted_keys(data))
    assert list(stored.vars).index("pcs") < list(stored.vars).index("pingr")  # pcs uses pingr
    year, month = year_month
    args = dict(year=year, month=month, days_in_month=31, smc=150, smc_year=1684 if year == 2026 else 0, psv=76,
                psv_days=31)
    assert bill(stored, render, **args) == bill(ELIT, render, **args)


def test_evaluation_order_follows_dependencies():
    order = evaluation_order({"total": "{{ b + a }}", "b": "{{ a * 2 }}", "a": 1, "other": 3})
    assert order.index("a") < order.index("b") < order.index("total")
    assert evaluation_order({"x": 1, "y": 2}) == ["x", "y"]
    # attribute names and plain words that are not vars are not dependencies
    assert evaluation_order({"a": "{{ now().a }}", "b": 1}) == ["a", "b"]


def test_cycle_between_vars_is_an_error(render):
    contract = parse_contract({"vars": {"a": "{{ b }}", "b": "{{ a }}"}, "per_smc": {"sale": "{{ a }}"}})
    with pytest.raises(ContractError, match="depend on each other"):
        variables(contract, render, year=2027, month=1, days_in_month=31, psv=80, psv_days=1, smc_month=0,
                  smc_year=0)
