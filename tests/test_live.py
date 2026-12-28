"""Live check of the GME site (opt-in: PSV_TARIFF_LIVE=1)."""
import asyncio
import os
from datetime import date

import pytest

from psv_tariff_pure.gme import GmeWebClient, day_prices
from psv_tariff_pure.meter import month_average

pytestmark = pytest.mark.skipif(not os.environ.get("PSV_TARIFF_LIVE"), reason="set PSV_TARIFF_LIVE=1")


def test_november_2026_from_the_gme_site():
    import aiohttp

    async def run():
        async with aiohttp.ClientSession() as session:
            async def executor(func, *args):
                return func(*args)
            return await GmeWebClient(session, executor).fetch(date(2026, 10, 25), date(2026, 11, 30))

    average, days = month_average(day_prices(asyncio.run(run())), 2026, 11)
    assert days == 30
    assert average == pytest.approx(90.279, abs=0.01)
