"""Config flow stub: HA needs this module to set up an entry; the discovery flow replaces it."""

from homeassistant.config_entries import ConfigFlow

from .const import DOMAIN


class DeltaConfigFlow(ConfigFlow, domain=DOMAIN):
    """No steps yet."""

    VERSION = 1
