"""Measured Delta M-series device facts; each comment names the observation."""

from typing import Final

ADVERT_GAP_MAX_SECONDS: Final = 2  # longest gap between adverts while nothing was connected, rounded up
IDLE_DISCONNECT_SECONDS: Final = 55  # idle links this long survived every test; 60 s dropped every time
CONNECT_TIMEOUT_SECONDS: Final = 10  # HA's floor; the proxy-path connect time is not yet measured
FIRMWARE_READ_ONCE: Final = False  # power and safety firmware read a placeholder 1.1.0 while waking up
