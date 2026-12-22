"""The per-model key lists, an M4 and an M8 side by side, and the log lines the soak check reads."""

import json
import logging
import re
from dataclasses import asdict, fields
from datetime import UTC, datetime
from pathlib import Path

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er

from custom_components.delta_m_series.const import (
    DOMAIN,
    MODEL_KEYS,
    PV3_KEYS,
    RATED_WATTS,
    UNTESTED_MODELS,
    ZIGBEE_KEYS,
)
from custom_components.delta_m_series.data import InverterData
from custom_components.delta_m_series.descriptions import DESCRIPTIONS, FIRMWARE_VERSION, LAST_EVENT, ZIGBEE_DESCRIPTIONS
from custom_components.delta_m_series.guards import LifetimeGuard, TodayGuard
from custom_components.delta_m_series.protocol import READS

from .captured import CAPTURED_REQUESTS, M4_DAY_VALUES, M8_SERIAL, M8_STATES, SERIAL, nak_frame
from .conftest import ADDRESS, M8_ADDRESS, M8_MODEL, MODEL, FakeInverter, poll, setup_entry, state_of, wh_of

M8_KEYS = MODEL_KEYS[M8_MODEL]
PACKAGE = Path(__file__).parent.parent / "custom_components" / "delta_m_series"
TRANSLATIONS = PACKAGE / "translations" / "en.json"


def test_every_model_key_is_an_allowlisted_read() -> None:
    """A key outside READS fails every poll of that model; the serial read belongs to connect."""
    assert set(MODEL_KEYS) == set(RATED_WATTS)
    allowed = {read.key for read in READS}
    for keys in MODEL_KEYS.values():
        assert len(set(keys)) == len(keys)
        assert set(keys) <= allowed
        assert "serial_number" not in keys


def test_the_m4_list_is_the_m8_list_without_the_third_string() -> None:
    """The M4 answers the third string's reads with noise, so it must never be asked."""
    assert MODEL_KEYS[MODEL] == tuple(key for key in M8_KEYS if key not in PV3_KEYS)
    assert set(PV3_KEYS) <= set(M8_KEYS)


DATASHEET_TRACKERS = {"M5-TL-US": 2, "M6-TL-US": 3, "M10-TL-US": 2, "M10-4-TL-US": 4}


@pytest.mark.parametrize("model", UNTESTED_MODELS)
def test_untested_models_read_their_trackers_and_are_rated_by_their_number(model: str) -> None:
    """A two-tracker model is never asked for PV3; a fourth tracker has no captured read, so it reads three."""
    assert MODEL_KEYS[model] == (M8_KEYS if DATASHEET_TRACKERS[model] >= 3 else MODEL_KEYS[MODEL])
    match = re.match(r"M(\d+)", model)
    assert match is not None
    assert RATED_WATTS[model] == int(match[1]) * 1000


def test_readings_sensors_and_names_match_the_keys() -> None:
    """One string is the key, the field, the sensor and the name; a miss in one is a silent gap."""
    names = json.loads(TRANSLATIONS.read_text(encoding="utf-8"))["entity"]["sensor"]
    assert {field.name for field in fields(InverterData)} == set(M8_KEYS)
    assert {description.key for description in DESCRIPTIONS} == set(M8_KEYS)
    assert set(names) == {
        description.translation_key for description in (*DESCRIPTIONS, LAST_EVENT, FIRMWARE_VERSION, *ZIGBEE_DESCRIPTIONS)
    }


def test_entities_without_a_device_class_have_an_icon() -> None:
    """A device class brings its own icon; anything else shows a generic one unless icons.json names it."""
    icons = json.loads((PACKAGE / "icons.json").read_text(encoding="utf-8"))["entity"]
    descriptions = (*DESCRIPTIONS, LAST_EVENT, FIRMWARE_VERSION, *ZIGBEE_DESCRIPTIONS)
    assert set(icons["sensor"]) == {d.translation_key for d in descriptions if d.device_class is None}
    switches = json.loads(TRANSLATIONS.read_text(encoding="utf-8"))["entity"]["switch"]
    assert set(icons["switch"]) == set(switches)
    assert set(icons["update"]) == {"firmware_update"}  # its class has an icon, but the chip says firmware


def test_every_form_field_is_described() -> None:
    """A field without a description leaves the user to guess what the form wants."""
    steps = json.loads(TRANSLATIONS.read_text(encoding="utf-8"))["config"]["step"]
    for step in steps.values():
        assert set(step.get("data_description", {})) == set(step.get("data", {}))


def test_only_ac_and_string_readings_are_carried_forward() -> None:
    """Counters, PV power and codes keep answering at night; carrying them would hide a real change."""
    last, now = (InverterData(**dict.fromkeys(M8_KEYS, value)) for value in (1, 2))
    fresh = {"lifetime_energy", "today_energy", "pv_power", "status_code", "error_code"}
    assert asdict(now.with_live_from(last)) == {key: 2 if key in fresh else 1 for key in M8_KEYS}


async def test_both_inverters_side_by_side(
    hass: HomeAssistant, fake_inverter: FakeInverter, fake_m8: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    """Equal last four digits must not mix up readings, sensors or devices; only the M8 has a third string."""
    m4_entry = await setup_entry(hass)
    m8_entry = await setup_entry(hass, address=M8_ADDRESS, model=M8_MODEL)
    await poll(hass, freezer)
    assert (m4_entry.unique_id, m8_entry.unique_id) == (SERIAL, M8_SERIAL)

    assert state_of(hass, "ac_power").state == str(M4_DAY_VALUES["ac_power"])
    for key, state in M8_STATES.items():
        assert (wh_of(hass, key, M8_SERIAL) if "energy" in key else state_of(hass, key, M8_SERIAL).state) == state

    registry, devices = er.async_get(hass), dr.async_get(hass)
    for entry, serial, model in ((m4_entry, SERIAL, MODEL), (m8_entry, M8_SERIAL, M8_MODEL)):
        registered = {e.unique_id for e in er.async_entries_for_config_entry(registry, entry.entry_id)}
        assert registered == {
            f"{serial}_{key}" for key in (*MODEL_KEYS[model], "last_event", *ZIGBEE_KEYS, "pause", "firmware", "firmware_version")
        }
        device = devices.async_get_device_by_identifier((DOMAIN, serial), entry.entry_id)
        assert device is not None
        assert (device.model, device.serial_number) == (model, serial)

    pv3 = {CAPTURED_REQUESTS[key] for key in PV3_KEYS}
    (m4_writes,), (m8_writes,) = fake_inverter.connections, fake_m8.connections
    assert not pv3 & {w.hex(" ") for w in m4_writes}
    assert pv3 <= {w.hex(" ") for w in m8_writes}
    assert (fake_inverter.connect_addresses, fake_m8.connect_addresses) == ([ADDRESS], [M8_ADDRESS])


async def test_the_log_says_which_inverter_a_line_is_about(
    hass: HomeAssistant,
    fake_inverter: FakeInverter,
    fake_m8: FakeInverter,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The soak check parses these lines, so the whole wording is pinned."""
    caplog.set_level(logging.DEBUG, logger="custom_components.delta_m_series")
    names = [(await setup_entry(hass)).title, (await setup_entry(hass, address=M8_ADDRESS, model=M8_MODEL)).title]
    fake_inverter.replies.update({key: nak_frame(key) for key in ("ac_power", "ac_voltage", "ac_current", "ac_frequency")})
    for _ in range(3):
        await poll(hass, freezer)

    messages = caplog.messages
    for name in names:
        pattern = re.compile(rf"Connected to {name} in \d+\.\d+ s, serial read in \d+ ms")
        assert len([m for m in messages if pattern.fullmatch(m)]) == 1
    assert [m for m in messages if m.startswith("Polling")] == ["Polling M4-TL-US 7890 every 300 s"]
    fetched = re.compile(r"Finished fetching M4-TL-US 7890 data in \d+\.\d+ seconds \(success: True\)")
    assert [m for m in messages if fetched.fullmatch(m)]
    # Users paste this log into public issues.
    ours = [r.getMessage() for r in caplog.records if r.name.startswith("custom_components.delta_m_series")]
    assert not [m for m in ours if ADDRESS in m or M8_ADDRESS in m]


def test_the_energy_guard_lines_keep_their_wording(caplog: pytest.LogCaptureFixture) -> None:
    """The soak check matches these two lines to find rejected readings."""
    caplog.set_level(logging.INFO, logger="custom_components.delta_m_series")
    lifetime = LifetimeGuard(4000)
    lifetime.seed(1000)
    lifetime.check(900, datetime(2026, 12, 11, tzinfo=UTC))
    today = TodayGuard()
    today.seed(50)
    today.check(0)
    assert caplog.messages == [
        "Ignoring lifetime energy reading 900 Wh, expected 1000 to 2881000 Wh",
        "Holding today's energy at 50 Wh until a second reading confirms 0 Wh",
    ]
