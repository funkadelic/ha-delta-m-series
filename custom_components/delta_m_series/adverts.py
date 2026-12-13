"""When a connect may start: only after an advert that is current."""

import asyncio
import time

from .const import ADVERT_GAP_MAX_SECONDS, ADVERT_WAIT_SECONDS


class AdvertWatch:
    """Remembers when the inverter was last heard, so a connect only follows a current advert."""

    def __init__(self) -> None:
        self._event = asyncio.Event()
        # A new client may connect to a device HA already knows; setup's first connect must not wait on a callback.
        self._heard = time.monotonic()

    def heard(self) -> None:
        """Record an advert and wake a poll that is waiting for one."""
        self._heard = time.monotonic()
        self._event.set()

    def forget(self) -> None:
        """Adverts from before a link say nothing about the inverter after it."""
        self._heard = float("-inf")

    async def current(self) -> bool:
        """True once an advert at most ADVERT_GAP_MAX_SECONDS old exists, waiting briefly for one."""
        if time.monotonic() - self._heard <= ADVERT_GAP_MAX_SECONDS:
            return True
        self._event.clear()
        try:
            async with asyncio.timeout(ADVERT_WAIT_SECONDS):
                await self._event.wait()
        except TimeoutError:
            return False
        return True
