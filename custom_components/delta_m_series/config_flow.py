"""Discovery of Delta M-series inverters by their advertised name."""

import re
from typing import Any, Final

from homeassistant.components.bluetooth import BluetoothServiceInfoBleak
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_ADDRESS

from .const import CONF_KEY, CONF_MODEL, DOMAIN

_NAME: Final = re.compile(r"(M[48]-TL-US)\s+SN:\s*([0-9]{4})\s*", re.ASCII)


class DeltaConfigFlow(ConfigFlow, domain=DOMAIN):
    """Confirm a discovered inverter from its advertisement alone; the flow never connects."""

    VERSION = 1

    _title: str
    _data: dict[str, str]

    async def async_step_bluetooth(self, discovery_info: BluetoothServiceInfoBleak) -> ConfigFlowResult:
        """Handle an advert whose name matches an M4 or M8."""
        if (match := _NAME.fullmatch(discovery_info.name)) is None:
            return self.async_abort(reason="not_supported")
        model, suffix = match.groups()
        # Model prefix plus suffix, so an M4 and an M8 with equal digits never collide.
        key = f"{model[:2]}-{suffix}"
        existing = next((e for e in self._async_current_entries() if e.data.get(CONF_KEY) == key), None)
        await self.async_set_unique_id(existing.unique_id if existing else key)
        self._abort_if_unique_id_configured(updates={CONF_ADDRESS: discovery_info.address})
        self._title = f"{model} {suffix}"
        self._data = {CONF_ADDRESS: discovery_info.address, CONF_KEY: key, CONF_MODEL: model}
        self.context["title_placeholders"] = {"name": self._title}
        return await self.async_step_bluetooth_confirm()

    async def async_step_bluetooth_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Create the entry once the user confirms."""
        if user_input is not None:
            return self.async_create_entry(title=self._title, data=self._data)
        self._set_confirm_only()
        return self.async_show_form(step_id="bluetooth_confirm", description_placeholders={"name": self._title})
