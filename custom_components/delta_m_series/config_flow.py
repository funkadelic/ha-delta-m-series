"""Discovery of Delta M-series inverters by their advertised name."""

import re
from typing import Any, Final

import probatio
from homeassistant.components.bluetooth import BluetoothServiceInfoBleak, async_discovered_service_info
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_ADDRESS

from .const import CONF_KEY, CONF_MODEL, DOMAIN, MODEL_KEYS

# Untested models are assumed to advertise like the M4 and M8, "<model>  SN: <4 digits>".
_NAME: Final = re.compile(rf"({'|'.join(map(re.escape, MODEL_KEYS))})\s+SN:\s*([0-9]{{4}})\s*", re.ASCII)


def _parse(info: BluetoothServiceInfoBleak) -> tuple[str, dict[str, str]] | None:
    """The entry title and data for a known M-series advert, or None for any other name."""
    if (match := _NAME.fullmatch(info.name)) is None:
        return None
    model, suffix = match.groups()
    # Model prefix plus suffix, so two models with equal digits never collide.
    key = f"{model.removesuffix('-TL-US')}-{suffix}"
    return f"{model} {suffix}", {CONF_ADDRESS: info.address, CONF_KEY: key, CONF_MODEL: model}


class DeltaConfigFlow(ConfigFlow, domain=DOMAIN):
    """Add an inverter from its advertisement alone; the flow never connects."""

    VERSION = 1

    _title: str
    _data: dict[str, str]

    def __init__(self) -> None:
        self._found: dict[str, tuple[str, dict[str, str]]] = {}

    async def _async_claim(self, title: str, data: dict[str, str], *, discovered: bool) -> None:
        """Take the inverter for this flow, or abort if it is already set up; only discovery may move its address."""
        key = data[CONF_KEY]
        existing = next((e for e in self._async_current_entries() if e.data.get(CONF_KEY) == key), None)
        await self.async_set_unique_id(existing.unique_id if existing else key, raise_on_progress=discovered)
        self._abort_if_unique_id_configured(updates={CONF_ADDRESS: data[CONF_ADDRESS]} if discovered else None)
        self._title, self._data = title, data

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """List inverters in range that are not set up, including ignored and dismissed ones."""
        configured = {entry.data.get(CONF_KEY) for entry in self._async_current_entries()}
        # Oldest first, so an inverter heard at two addresses keeps the newer one.
        for info in sorted(async_discovered_service_info(self.hass, connectable=True), key=lambda info: info.time):
            if (parsed := _parse(info)) is not None and parsed[1][CONF_KEY] not in configured:
                self._found[parsed[1][CONF_KEY]] = parsed
        # After the scan, so a form left open still gets the current address.
        if user_input is not None:
            # An open discovery prompt for the same inverter must not block this choice.
            await self._async_claim(*self._found[user_input[CONF_KEY]], discovered=False)
            return self.async_create_entry(title=self._title, data=self._data)
        if not self._found:
            return self.async_abort(reason="no_devices_found")
        titles = {key: title for key, (title, _data) in self._found.items()}
        return self.async_show_form(
            step_id="user", data_schema=probatio.Schema({probatio.Required(CONF_KEY): probatio.In(titles)})
        )

    async def async_step_bluetooth(self, discovery_info: BluetoothServiceInfoBleak) -> ConfigFlowResult:
        """Handle an advert whose name matches a known M-series model."""
        if (parsed := _parse(discovery_info)) is None:
            return self.async_abort(reason="not_supported")
        await self._async_claim(*parsed, discovered=True)
        self.context["title_placeholders"] = {"name": self._title}
        return await self.async_step_bluetooth_confirm()

    async def async_step_bluetooth_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Create the entry once the user confirms."""
        if user_input is not None:
            return self.async_create_entry(title=self._title, data=self._data)
        self._set_confirm_only()
        return self.async_show_form(step_id="bluetooth_confirm", description_placeholders={"name": self._title})
