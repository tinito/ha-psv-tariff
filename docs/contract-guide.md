# Contract guide

PSV Tariff computes the gas bill from a **contract written in YAML**. This guide explains the
format, how to write it from your invoices, and how to check it. Section 4 is a ready-made brief
for an AI assistant that reads your invoices and writes the contract for you.

## 1. Format

```yaml
name: My supplier, My offer           # shown as the integration title
vars:                                 # optional; a var can use other vars
  index: "{{ psv * 10.875 / 1000 }}"  # the monthly PSV (EUR/MWh) in EUR/Smc
  spread: 0.09
  ccr: {2026-07: 0.03151, 2026-10: 0.025212}   # in force from each month on
per_smc:                              # EUR/Smc before taxes, one entry per invoice line
  sale: "{{ index + spread + 0.007946 + ccr }}"
  network: 0.2797                     # network and system charges, average per Smc
per_month:                            # EUR/month before taxes
  sale: 5.50
  network: 3.97
excise: national                      # see "Taxes"
regional_surcharge: 0
vat: domestic
months:                               # values printed on an invoice, for that month only
  2026-11: {index: 0.979113}
```

Every value is a number or a **Home Assistant template** that must render a number. Templates can
use:

| Variable | Meaning |
|---|---|
| `psv` | monthly average of the PSV day-ahead price so far, EUR/MWh |
| `psv_days` | gas days in that average |
| `smc_month` | Smc of the month so far |
| `smc_year` | Smc of the calendar year before this month |
| `year`, `month`, `days_in_month` | the month being priced |
| the names in `vars` | a var can use the others, in any order (no cycles) |

The bill is:

    taxable = sum of per_smc x Smc + sum of per_month x share of the month + excise + surcharge
    total   = taxable + VAT

### Vars that change over time

A var written as a mapping of months is a **history**: each value is in force from its month on.
Use it for the values that ARERA or the supplier change every quarter (CCR, network and system
charges): add a line when an invoice shows a new value, and the months before keep theirs.

`months` replaces vars **for one month only**. Use it for the values printed on an invoice, such as
the supplier's own monthly index: that month's bill then matches the invoice, while the months
without an invoice keep the estimate from the GME PSV.

### Units: Smc, m³ and kWh

All prices are per **Smc** (standard cubic metre). The gas sensor is converted by the
integration: m³ read on the meter times the correction factor C of the invoice, or kWh divided by
the kWh per Smc. The PSV is in **EUR/MWh**, as GME publishes it: a template converts it to EUR/Smc
with the energy of one Smc, about 10.7–10.9 kWh/Smc (the invoice's PCS, in GJ/Smc, times 277.78).

### Taxes

| Key | Values |
|---|---|
| `excise` | `national` (the default): the excise of the civil uses, 0.044 EUR/Smc up to 120 Smc a year, 0.175 to 480, 0.170 to 1560, 0.186 above. A number for a flat rate, or a list of brackets: `[{up_to: 120, rate: 0.044}, ..., {up_to: null, rate: 0.186}]` |
| `regional_surcharge` | same forms, `0` by default (some regions have none) |
| `vat` | `domestic` (the default): 10% on the first 480 Smc of the calendar year, 22% above. A fraction for a single rate, or `{reduced: 0.10, standard: 0.22, reduced_smc: 480}` |

Brackets count the Smc of the **calendar year**: a month that crosses a bracket is split, as on
the invoice. With `domestic` VAT the share of a month's Smc within the 480 Smc pays 10%, and the
fixed fees are split by the same share.

## 2. Writing it from an invoice

Italian gas invoices show the lines under these headings:

| Invoice | Contract |
|---|---|
| *Spesa per la materia gas naturale*, quota energia: index (e.g. PINGr, PSV), spread, ADEGUAM_PCS, QVD, CCR, CPR, discounts, in EUR/Smc | `per_smc.sale`, with the index and the values that change in `vars` |
| *Spesa per la materia*, quota fissa (EUR/month) | `per_month.sale` |
| *Spesa per il trasporto e la gestione del contatore* and *oneri di sistema*, quota variabile | `per_smc.network`: total of the lines / Smc of the month |
| same, quota fissa | `per_month.network` |
| *Imposte*: accisa, addizionale regionale | `excise`, `regional_surcharge` |
| *IVA* | `vat` |
| other monthly lines (services, consulting) | more `per_month` entries |

Leave out the TV licence fee, one-off charges, and the recalculation of past months.

## 3. Checking it

Use the action `psv_tariff.calculate_bill` with the Smc of an invoice and the Smc of the year
before that month:

```yaml
action: psv_tariff.calculate_bill
data:
  month: "2026-10"
  smc: 54
  smc_year: 1451
  expected_total: 115.28
```

The response has every component, the PSV used and the difference from the invoice. With the
invoice's values under `months`, a correct contract stays within a few cents; the rest is the
supplier's rounding of each line.

## 4. Brief for an AI assistant

Copy this text into an AI assistant together with the PDF of the contract (CTE / scheda sintetica)
and two to four recent gas invoices. Remove personal data you do not want to share (name,
address, PDR, tax code, IBAN): they are not needed.

> You are writing a gas contract for the Home Assistant integration "PSV Tariff". Read the
> attached contract conditions and invoices and produce one YAML document in exactly this format:
>
> ```yaml
> name: <supplier> <offer name>
> vars: {<name>: <number, template, or {YYYY-MM: value}>, ...}
> per_smc: {<name>: <number or template>, ...}     # EUR/Smc before taxes
> per_month: {<name>: <number or template>, ...}   # EUR/month before taxes
> excise: national
> regional_surcharge: <number or brackets>
> vat: domestic
> months: {YYYY-MM: {<var>: <number>, ...}, ...}
> ```
>
> Rules:
> 1. Templates use Jinja syntax and may use only: `psv` (monthly PSV day-ahead, EUR/MWh),
>    `psv_days`, `smc_month`, `smc_year`, `year`, `month`, `days_in_month` and the names in `vars`
>    defined before. All prices in EUR/Smc.
> 2. Write the supplier's index as a var computed from `psv`: `"{{ psv * K / 1000 }}"` with K in
>    kWh/Smc (about 10.7–10.9; the PCS in GJ/Smc times 277.78). If the invoice prints the index of
>    the month, put it under `months` for that month.
> 3. `per_smc` must contain the supplier sale price (index, spread, PCS adjustment, QVD, CCR, CPR,
>    discounts) and the network and system charges per Smc (total of their variable lines divided
>    by the Smc). `per_month` must contain every fixed line: supplier fixed fee, network fixed fee,
>    other recurring lines. Leave out the TV licence fee, one-off charges and recalculations.
> 4. Values that change over time (CCR, network charges) go in `vars` as `{YYYY-MM: value}`
>    histories, one entry per month in which they changed.
> 5. Use `excise: national` unless the invoice shows different excise rates. Put the regional
>    surcharge in `regional_surcharge` (0 if absent). Use `vat: domestic` for a home.
> 6. Verify the YAML against every invoice: compute the taxable amount (per-Smc components × Smc,
>    monthly fees, excise on the brackets of the year's Smc) and the total with VAT. Report a table
>    with month, Smc, Smc of the year before, computed total, invoice total, difference. If a
>    difference is more than €0.05, find the cause and fix the YAML before answering.
> 7. Answer with: the YAML, the verification table, the list of values to update over time and
>    where to find them on the invoice, and any inconsistency found in the documents.

Then paste the YAML in the integration options and confirm it with `calculate_bill`.

## 5. Examples

- [ELIT StartMyHome (gas)](../examples/elit-startmyhome-gas.yaml): monthly supplier index that
  follows the PSV, PCS adjustment, quarterly CCR and network charges, invoice values for
  August–November 2026. Reproduces those invoices within €0.03.
- [Template for another supplier](../examples/met-gas-placeholder.yaml): to be completed with the
  values of the offer.
