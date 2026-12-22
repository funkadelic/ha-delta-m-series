"""The firmware update check: silent until the user enables it, then one read of the firmware list a day."""

import logging
from typing import Any
from unittest.mock import patch

import aiohttp
import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.update import DOMAIN as UPDATE_DOMAIN
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from custom_components.delta_m_series.const import DOMAIN, FIRMWARE_LIST_MAX_BYTES, FIRMWARE_LIST_URL
from custom_components.delta_m_series.coordinator import DeltaCoordinator
from custom_components.delta_m_series.firmware import newest_listed

from .captured import SERIAL, ack_frame
from .conftest import FakeInverter, poll, set_pause, setup_entry, state_of

DAY = 24 * 3600 + 1
# File names as served on 2026-12-22, out of order so the newest is not simply the last.
FILES = (
    "MARIO_SYS_03.02.04_PWR_01.06.03_ENS_01.06.01.bin",
    "MARIO_SYS_02.02.14_PWR_01.04.09_ENS_01.04.03.bin",
    "MARIO_SYS_03.01.17_PWR_01.05.15_ENS_01.05.02.bin",
    "MARIO_SYS_03.02.03_PWR_01.06.03_ENS_01.06.01.bin",
)


def page(*names: str) -> str:
    return "<pre>" + "\n".join(f'<a href="{name}">{name}</a>   01-Nov-2023 10:06   786432' for name in names) + "</pre>"


def enable(hass: HomeAssistant) -> None:
    """Opt in, as a user does in the entity's settings."""
    er.async_get(hass).async_get_or_create(UPDATE_DOMAIN, DOMAIN, f"{SERIAL}_firmware", disabled_by=None)


def firmware(hass: HomeAssistant) -> State:
    entity_id = er.async_get(hass).async_get_entity_id(UPDATE_DOMAIN, DOMAIN, f"{SERIAL}_firmware")
    assert entity_id is not None
    state = hass.states.get(entity_id)
    assert state is not None
    return state


def versions(hass: HomeAssistant) -> tuple[str, str | None, str | None]:
    state = firmware(hass)
    return state.state, state.attributes["installed_version"], state.attributes["latest_version"]


def fetched(aioclient_mock: AiohttpClientMocker) -> list[tuple[str, str]]:
    return [(method.upper(), str(url)) for method, url, *_ in aioclient_mock.mock_calls]


async def test_nothing_is_fetched_until_the_user_enables_it(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(FIRMWARE_LIST_URL, text=page(*FILES))
    await setup_entry(hass)
    await poll(hass, freezer, seconds=DAY)
    registry = er.async_get(hass)
    entity_id = registry.async_get_entity_id(UPDATE_DOMAIN, DOMAIN, f"{SERIAL}_firmware")
    assert entity_id is not None
    entry = registry.async_get(entity_id)
    assert entry is not None
    assert entry.disabled_by is er.RegistryEntryDisabler.INTEGRATION
    assert fetched(aioclient_mock) == []


async def test_enabled_reads_only_the_list_once_a_day(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(FIRMWARE_LIST_URL, text=page(*FILES))
    enable(hass)
    await setup_entry(hass)
    await poll(hass, freezer)
    assert versions(hass) == ("on", "3.2.3", "3.2.4")
    assert firmware(hass).attributes["supported_features"] == 0  # no install
    assert "entity_picture" not in firmware(hass).attributes  # a picture would hide the icon
    assert fetched(aioclient_mock) == [("GET", FIRMWARE_LIST_URL)]
    await poll(hass, freezer, seconds=DAY)
    assert fetched(aioclient_mock) == [("GET", FIRMWARE_LIST_URL)] * 2


async def test_no_update_when_the_newest_is_installed(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(FIRMWARE_LIST_URL, text=page(*FILES[1:]))
    enable(hass)
    await setup_entry(hass)
    await poll(hass, freezer)
    assert versions(hass) == ("off", "3.2.3", "3.2.3")
    assert firmware(hass).name.endswith("Firmware update")
    await set_pause(hass, True)
    assert versions(hass) == ("off", "3.2.3", "3.2.3")  # known without the inverter


@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        ({"exc": aiohttp.ClientError("boom")}, "Could not read the firmware list: boom"),
        ({"exc": TimeoutError()}, "Could not read the firmware list: TimeoutError"),
        ({"status": 404}, "Could not read the firmware list: "),
        ({"text": "<html>moved</html>"}, "names no version"),
        ({"text": page(FILES[0].replace("03.02.04", "09.00.00")) + " " * FIRMWARE_LIST_MAX_BYTES}, "larger than expected"),
    ],
)
async def test_a_failed_check_keeps_the_last_version(
    hass: HomeAssistant,
    fake_inverter: FakeInverter,
    freezer: FrozenDateTimeFactory,
    aioclient_mock: AiohttpClientMocker,
    caplog: pytest.LogCaptureFixture,
    answer: dict[str, Any],
    reason: str,
) -> None:
    caplog.set_level(logging.INFO, logger="custom_components.delta_m_series")
    aioclient_mock.get(FIRMWARE_LIST_URL, text=page(*FILES))
    enable(hass)
    await setup_entry(hass)
    await poll(hass, freezer)
    aioclient_mock.clear_requests()
    aioclient_mock.get(FIRMWARE_LIST_URL, **answer)
    await poll(hass, freezer, seconds=DAY)
    assert len(fetched(aioclient_mock)) == 1
    assert versions(hass) == ("on", "3.2.3", "3.2.4")
    assert reason in caplog.text


async def test_unknown_until_the_inverter_gave_its_version(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(FIRMWARE_LIST_URL, text=page(*FILES))
    fake_inverter.errors["firmware_system"] = TimeoutError("slow")
    enable(hass)
    await setup_entry(hass)
    assert versions(hass) == ("unknown", None, "3.2.4")


async def test_the_version_sensor_needs_no_opt_in(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory, aioclient_mock: AiohttpClientMocker
) -> None:
    await setup_entry(hass)
    await poll(hass, freezer)
    assert state_of(hass, "firmware_version").state == "3.2.3"
    await set_pause(hass, True)
    assert state_of(hass, "firmware_version").state == "3.2.3"
    assert fetched(aioclient_mock) == []


async def test_a_new_version_shows_with_the_poll_that_read_it(
    hass: HomeAssistant, fake_inverter: FakeInverter, freezer: FrozenDateTimeFactory
) -> None:
    """At night the next poll can be half an hour away."""
    await setup_entry(hass)
    await poll(hass, freezer)
    fake_inverter.replies["firmware_system"] = ack_frame("firmware_system", bytes((3, 2, 4)))
    fake_inverter.drop()
    await poll(hass, freezer)
    assert state_of(hass, "firmware_version").state == "3.2.4"


async def test_a_version_read_before_the_device_exists_shows_after_setup(
    hass: HomeAssistant, fake_inverter: FakeInverter
) -> None:
    """The sensor of a new inverter must not wait for the next poll."""
    refresh = DeltaCoordinator.async_config_entry_first_refresh

    async def refresh_and_read_all(coordinator: DeltaCoordinator) -> None:
        await refresh(coordinator)
        assert coordinator._extras is not None
        await coordinator._extras

    with patch.object(DeltaCoordinator, "async_config_entry_first_refresh", refresh_and_read_all):
        await setup_entry(hass)
    assert state_of(hass, "firmware_version").state == "3.2.3"


async def test_the_version_sensor_is_unavailable_until_the_version_is_read(
    hass: HomeAssistant, fake_inverter: FakeInverter
) -> None:
    fake_inverter.errors["firmware_system"] = TimeoutError("slow")
    await setup_entry(hass)
    assert state_of(hass, "firmware_version").state == "unavailable"


async def test_an_untested_model_gets_no_check(hass: HomeAssistant, fake_inverter: FakeInverter) -> None:
    entry = await setup_entry(hass, model="M5-TL-US")
    entities = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    assert entities
    assert UPDATE_DOMAIN not in {entity.domain for entity in entities}


@pytest.mark.parametrize(
    ("names", "newest"),
    [
        (FILES, "3.2.4"),
        (("MARIO_SYS_03.02.04_PWR_01.06.03_ENS_01.06.01.bin", "MARIO_SYS_03.10.00_PWR_01.06.03_ENS_01.06.01.bin"), "3.10.0"),
        (
            (
                "MARIO_SYS_03.02.04_PWR_01.06.03_ENS_01.06.01.bin",
                "MARIO_SYS_09.00.00_PWR_01.06.03_ENS_01.06.01.bin.bak",
                "OLD_MARIO_SYS_09.00.01_PWR_01.06.03_ENS_01.06.01.bin",
                "MARIO_SYS_09.00.02_PWR_........_ENS_01.06.01.bin",
            ),
            "3.2.4",
        ),
        (("OTHER_SYS_09.00.00_PWR_01.06.03_ENS_01.06.01.bin", "MARIO_SYS_9.0.0.bin"), None),
        ((), None),
    ],
)
def test_newest_listed(names: tuple[str, ...], newest: str | None) -> None:
    assert newest_listed(page(*names)) == newest
