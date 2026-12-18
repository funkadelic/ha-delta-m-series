"""Opening one BLE link through HA's Bluetooth stack, gated on a current advert."""

import time
from collections.abc import Callable
from functools import partial

from bleak.backends.device import BLEDevice
from bleak.exc import BleakError
from bleak_retry_connector import BleakClientWithServiceCache, BleakNotFoundError, establish_connection
from homeassistant.components import bluetooth
from homeassistant.core import HomeAssistant

from .adverts import AdvertWatch
from .const import CONNECT_ATTEMPTS

type OnDisconnect = Callable[[list[float], BleakClientWithServiceCache], None]


async def async_find_device(hass: HomeAssistant, address: str, adverts: AdvertWatch) -> BLEDevice:
    """The device to connect to, once a current advert exists."""
    device = None
    if await adverts.current():
        device = bluetooth.async_ble_device_from_address(hass, address, connectable=True)
    if device is None:
        raise BleakNotFoundError(
            bluetooth.async_address_reachability_diagnostics(hass, address, bluetooth.BluetoothReachabilityIntent.CONNECTION)
        )
    return device


async def async_open_link(
    device: BLEDevice, address: str, name: str, on_disconnect: OnDisconnect
) -> tuple[BleakClientWithServiceCache, float]:
    """Connect; return the client and when the link came up."""
    # on_disconnect gets this cell: when the link came up, or when a failed attempt ended.
    up = [float("inf")]
    try:
        client = await establish_connection(
            BleakClientWithServiceCache,
            device,
            name,
            disconnected_callback=partial(on_disconnect, up),
            max_attempts=CONNECT_ATTEMPTS,  # Home Assistant picks the proxy again for each one
        )
    except BleakError as err:
        # The connector adds the address to its message, which ends up in logs that users post.
        err.args = (str(err).replace(f" - {address}", "").replace(address, name),)
        raise
    finally:
        up[0] = time.monotonic()
    return client, up[0]
