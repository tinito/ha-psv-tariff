"""PSV day-ahead gas prices from the Gestore dei Mercati Energetici (GME).

The source is the ZIP of daily XML files behind the public download page of the GME gas market
(MGP-GAS, continuous trading, "SintesiScambio"): no credentials, but not a documented interface.
Each file is one trading session and lists the products traded in it; the day-ahead product of a
gas day is named `MGP-YYYY-MM-DD` and can be traded in several sessions (a weekend's days are
traded on Friday).

The price of a gas day is the volume-weighted average price of its MGP product over all the
sessions in which it was traded; a day without trades takes the control price of its last
session. Prices are in EUR/MWh, as published. The parse functions are pure and tested; the
client only does the I/O.
"""
from __future__ import annotations

import io
import zipfile
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from xml.etree import ElementTree
from zoneinfo import ZoneInfo

ROME = ZoneInfo("Europe/Rome")
WEB_URL = (
    "https://gme.mercatoelettrico.org/DesktopModules/GmeDownload/API/ExcelDownload/downloadzipfile"
    "?DataInizio={start}&DataFine={end}&Date={end}&Mercato=MGPGAS&Settore=SintesiScambio&FiltroDate=InizioFine"
)
WEB_HEADERS = {
    "moduleid": "12091",
    "referer": "https://gme.mercatoelettrico.org/it-it/Home/Esiti/Gas/MGP-GAS/Download/NegoziazioneContinua",
    "tabid": "1869",
    "userid": "-1",
}
MAX_DAYS = 30  # the site refuses longer ranges
SOURCE_NAME = "Gestore dei Mercati Energetici S.p.A."
PRODUCT_PREFIX = "MGP-"


class GmeError(Exception):
    """GME data could not be retrieved or parsed."""


@dataclass(frozen=True, slots=True)
class SessionResult:
    """The day-ahead product of `day` in the session of `session`."""

    session: date
    day: date
    average: float | None   # EUR/MWh, volume-weighted price of the session's trades
    control: float | None   # EUR/MWh
    volume: float           # MWh


def _number(text: str | None) -> float | None:
    if text is None or not text.strip():
        return None
    text = text.strip()
    return float(text.replace(".", "").replace(",", ".")) if "," in text else float(text)


def _day(text: str | None) -> date:
    return datetime.strptime((text or "").strip(), "%Y%m%d").date()


def parse_web_zip(data: bytes) -> list[SessionResult]:
    """Parse the GME site ZIP: one `<session>MGPGASSintesiScambio.xml` per session."""
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as err:
        raise GmeError("the GME site did not return a ZIP archive") from err
    results: list[SessionResult] = []
    with archive:
        for name in sorted(archive.namelist()):
            try:
                root = ElementTree.parse(archive.open(name)).getroot()
            except ElementTree.ParseError as err:
                raise GmeError(f"{name}: {err}") from err
            for row in root.iter("negoziazione_continua"):
                product = (row.findtext("NomeProdotto") or "").strip()
                if not product.startswith(PRODUCT_PREFIX):
                    continue
                try:
                    day = date.fromisoformat(product[len(PRODUCT_PREFIX):])
                    session = _day(row.findtext("DataSessione"))
                except ValueError:
                    continue
                results.append(SessionResult(session, day, _number(row.findtext("PrezzoMedio")),
                                             _number(row.findtext("PrezzoControllo")),
                                             _number(row.findtext("Volumi")) or 0.0))
    return results


def day_prices(results: Iterable[SessionResult]) -> dict[date, float]:
    """Price (EUR/MWh) of each gas day: volume-weighted over its sessions, else the last control price."""
    by_day: dict[date, list[SessionResult]] = defaultdict(list)
    for result in results:
        by_day[result.day].append(result)
    prices: dict[date, float] = {}
    for day, rows in by_day.items():
        traded = [r for r in rows if r.average is not None and r.volume > 0]
        if traded:
            prices[day] = sum(r.average * r.volume for r in traded) / sum(r.volume for r in traded)
            continue
        controls = [r for r in sorted(rows, key=lambda r: r.session) if r.control is not None]
        if controls:
            prices[day] = controls[-1].control
    return prices


def chunks(start: date, end: date, days: int = MAX_DAYS) -> list[tuple[date, date]]:
    """Split [start, end] into ranges the site accepts."""
    ranges = []
    while start <= end:
        stop = min(end, start + timedelta(days=days - 1))
        ranges.append((start, stop))
        start = stop + timedelta(days=1)
    return ranges


class GmeWebClient:
    """Download from the public GME site (no credentials)."""

    def __init__(self, session, executor) -> None:
        self._session = session
        self._executor = executor  # async callable(func, *args) running func off the event loop

    async def fetch(self, start: date, end: date) -> list[SessionResult]:
        """Results of the sessions from `start` to `end` (session dates)."""
        results: list[SessionResult] = []
        for first, last in chunks(start, end):
            url = WEB_URL.format(start=first.strftime("%Y%m%d"), end=last.strftime("%Y%m%d"))
            async with self._session.get(url, headers=WEB_HEADERS, timeout=60) as response:
                if response.status == 404:
                    continue  # no session in the range
                if response.status != 200:
                    raise GmeError(f"GME site answered {response.status}")
                data = await response.read()
            results.extend(await self._executor(parse_web_zip, data))
        return results
