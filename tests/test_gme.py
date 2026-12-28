import io
import zipfile
from datetime import date

import pytest

from psv_tariff_pure.gme import GmeError, chunks, day_prices, parse_web_zip

SESSION = """<?xml version="1.0" standalone="yes"?>
<NewDataSet>
  <negoziazione_continua>
    <DataSessione>{session}</DataSessione><NomeProdotto>MGP-2026-11-06</NomeProdotto>
    <PrezzoMedio>{average}</PrezzoMedio><PrezzoControllo>93.767</PrezzoControllo><Volumi>{volume}</Volumi>
  </negoziazione_continua>
  <negoziazione_continua>
    <DataSessione>{session}</DataSessione><NomeProdotto>MGP-2026-11-07</NomeProdotto>
    <PrezzoControllo>{control}</PrezzoControllo><PosizioniAperte>0</PosizioniAperte>
  </negoziazione_continua>
  <negoziazione_continua>
    <DataSessione>{session}</DataSessione><NomeProdotto>WD-2026-46</NomeProdotto>
    <PrezzoMedio>92.5</PrezzoMedio><Volumi>1000</Volumi>
  </negoziazione_continua>
</NewDataSet>"""


def _zip(files):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, text in files.items():
            archive.writestr(name, text)
    return buffer.getvalue()


def test_parse_and_weight_the_sessions():
    data = _zip({
        "20261104MGPGASSintesiScambio.xml": SESSION.format(session="20261104", average=90, volume=100, control=95),
        "20261105MGPGASSintesiScambio.xml": SESSION.format(session="20261105", average=93, volume=200, control=96),
    })
    results = parse_web_zip(data)
    assert {r.day for r in results} == {date(2026, 11, 6), date(2026, 11, 7)}   # WD product ignored
    prices = day_prices(results)
    assert prices[date(2026, 11, 6)] == pytest.approx((90 * 100 + 93 * 200) / 300)
    assert prices[date(2026, 11, 7)] == 96   # not traded: control price of the last session


def test_not_a_zip():
    with pytest.raises(GmeError):
        parse_web_zip(b'{"Message":"InvalidFilter"}')


def test_chunks():
    assert chunks(date(2026, 11, 24), date(2026, 12, 28)) == [
        (date(2026, 11, 24), date(2026, 12, 23)), (date(2026, 12, 24), date(2026, 12, 28))]
