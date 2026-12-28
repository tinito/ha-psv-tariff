"""Constants of the PSV Tariff integration."""
from datetime import timedelta

DOMAIN = "psv_tariff"

CONF_GAS_SENSOR = "gas_sensor"
CONF_CORRECTION_FACTOR = "correction_factor"
CONF_KWH_PER_SMC = "kwh_per_smc"
CONF_SMC_YEAR = "smc_year"
CONF_CONTRACT = "contract"

DEFAULT_CORRECTION_FACTOR = 1.0   # coefficient C of the invoice: Smc per m³ read on the meter
DEFAULT_KWH_PER_SMC = 9.45        # lower heating value, for sensors that measure the gas in kWh

UPDATE_INTERVAL = timedelta(minutes=30)
DAY_AHEAD_HOUR = 15          # the day-ahead product of tomorrow is traded until the afternoon
STORAGE_VERSION = 1
SERVICE_CALCULATE_BILL = "calculate_bill"
SERVICE_SET_COUNTERS = "set_counters"
