# PSV Tariff

Home Assistant integration that computes what natural gas costs under an Italian contract indexed
to the **PSV** (Punto di Scambio Virtuale) day-ahead price. It works from a gas sensor and a
contract you describe in YAML: index, spread, network and system charges, fixed fees, excise
brackets, regional surcharge and VAT.

- **Any PSV-indexed formula.** The contract is a YAML document with templates, so the index,
  spreads, discounts and fees of any offer can be written down. Values that change every quarter
  are kept as a history ("in force from this month"), and the values printed on an invoice can be
  set for their month.
- **Taxes by the calendar year.** The excise brackets of the civil uses and the 10% VAT on the
  first 480 Smc of the year follow the Smc used since 1 January, as on the invoice.
- **Matches the invoice.** The August–November 2026 invoices of the author's contract are
  reproduced within €0.03.
- **Prices without credentials.** The PSV day-ahead prices come from the public download of the
  GME gas market (MGP-GAS). History is read from GME on demand.
- **Energy dashboard.** *Cost this month* works as the gas cost entity (`stat_cost`), with a gas
  sensor in m³ or in kWh.
- **Check your contract.** The `psv_tariff.calculate_bill` action prices a past month from the Smc
  of an invoice and returns the difference.

## Entities

| Entity | Unit | Notes |
|---|---|---|
| Price now | EUR/m³ | EUR per Smc of the next Smc: per-Smc components, excise, surcharge and VAT (fixed fees excluded); `per_kwh` attribute |
| Cost this month | EUR | `total`, resets every month; monthly fees counted by the share of the month elapsed |
| Gas this month | m³ | Smc of the month |
| Gas this year | m³ | Smc since 1 January (drives the excise and VAT brackets) |
| Cost last month | EUR | bill of the previous month, with the breakdown |
| PSV today | EUR/MWh | price of today's gas day |
| PSV this month | EUR/MWh | average of the month's gas days so far |

The breakdown of every bill (each `per_smc` and `per_month` component, excise, surcharge,
taxable, VAT) is in the attributes of the cost sensors.

## Installation

1. HACS / Marketplace → custom repository `tinito/ha-psv-tariff` (Integration), install, restart.
2. Settings → Devices & services → Add integration → **PSV Tariff**.
3. Pick the gas sensor: a cumulative sensor of the gas used, in m³ (the meter) or in kWh (for
   example an estimate from the boiler's burner). For volumes set the **correction factor C**
   printed on the invoice (Smc per m³); for energy set the **kWh per Smc** (9.45 by default, the
   lower heating value of natural gas).
4. Enter the **Smc of this year before this month** (add up the invoices since January). The Smc of
   the current month so far are read from the statistics of the gas sensor.
5. Write the contract: see the **[contract guide](docs/contract-guide.md)**. Examples are in
   [examples](examples/).
6. Energy dashboard → gas consumption → *Use an entity tracking the total costs* → **Cost this
   month**.

Change the sensor, the conversion or the contract in the integration's options. To correct the
counters (a reading of the real meter, a new invoice) use the action **PSV Tariff: Set counters**.

## Actions

### `psv_tariff.calculate_bill`

Prices a month from the Smc of an invoice with the contract and the month's PSV:

```yaml
action: psv_tariff.calculate_bill
data:
  month: "2026-11"
  smc: 179
  smc_year: 1505        # Smc of the year before November
  expected_total: 356.65
```

The response has the breakdown, the total and the difference from `expected_total`.

### `psv_tariff.set_counters`

Sets the Smc of this month so far (`smc_month`) or of the year before this month (`smc_year`).

## How it works

- **PSV:** the GME site publishes the results of every MGP-GAS trading session. The day-ahead
  product of a gas day (`MGP-YYYY-MM-DD`) is traded in one or more sessions before it. Its price is
  the volume-weighted average of its trades, or the control price of its last session when it had
  no trades. The monthly PSV is the arithmetic mean of the month's gas days. Prices are downloaded
  once a day, from the sessions of the week before the month to today, with an extra attempt in
  the afternoon until tomorrow's price is there.
- **Gas:** every increase of the gas sensor is converted to Smc and added to the month. A counter
  that goes back (reset or glitch) is ignored, and so is a jump of more than 50 Smc.
- **Month end:** the closed month becomes *Cost last month*, and its Smc are added to the year.
  The counters of the year restart on 1 January.
- **Bill:** per-Smc components times the Smc, monthly fees times the share of the month, excise and
  regional surcharge on the brackets of the year's Smc, then VAT. The share of the month within the
  480 Smc of the year pays 10% VAT, the rest 22%, and the fixed fees are split the same way.

## Limits

- The supplier's index is not always the GME price: the author's supplier publishes a monthly
  index (PINGr) that follows the GME monthly PSV within 0.3% once converted with 10.875 kWh/Smc.
  Copy the invoice values under `months` when the invoice arrives.
- Network and system charges have brackets on the yearly Smc too; the contract uses the average per
  Smc of the latest invoice.
- A gas sensor in kWh is an estimate: its kWh per Smc is the gas's heating value, not the invoice's
  PCS adjustment.

## Development

Pure modules (GME parsing, contract, month accounting) have tests that run without Home Assistant:

```bash
pip install pytest jinja2 pyyaml
pytest -p no:homeassistant
```

`PSV_TARIFF_LIVE=1 pytest -p no:homeassistant tests/test_live.py` (with `aiohttp`) downloads
November 2026 from the GME site and checks the monthly average.

The integration tests in `tests_ha` run Home Assistant with the price download mocked:

```bash
pip install pytest-homeassistant-custom-component
pytest tests_ha
```

Data source: Gestore dei Mercati Energetici S.p.A. — MGP-GAS results. Not affiliated with GME or
ARERA.
