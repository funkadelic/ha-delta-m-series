"""Untested models are set up like the tested ones and ask their owner for a report."""

import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er, issue_registry as ir
from pytest_homeassistant.components.diagnostics import get_diagnostics_for_config_entry
from pytest_homeassistant.typing import ClientSessionGenerator

from custom_components.delta_m_series.const import CONF_KEY, CONF_MODEL, DOMAIN, MODEL_KEYS, UNTESTED_MODELS

from .captured import M8_SERIAL, M8_STATES
from .conftest import M8_ADDRESS, FakeInverter, inject_advert, setup_entry, state_of

COMPONENT = Path(__file__).parent.parent / "custom_components" / "delta_m_series"


@pytest.mark.parametrize("model", UNTESTED_MODELS)
async def test_an_untested_model_is_set_up_and_asks_for_a_report(hass: HomeAssistant, fake_m8: FakeInverter, model: str) -> None:
    """A discovered untested model gets its tracker sensors and raises one issue whose link holds no identity."""
    inject_advert(hass, M8_ADDRESS, f"{model}  SN: 7890")
    await hass.async_block_till_done(wait_background_tasks=True)
    (flow,) = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    result = await hass.config_entries.flow.async_configure(flow["flow_id"], {})
    assert result["title"] == f"{model} 7890"
    assert result["data"] == {CONF_ADDRESS: M8_ADDRESS, CONF_KEY: f"{model.removesuffix('-TL-US')}-7890", CONF_MODEL: model}
    await hass.async_block_till_done(wait_background_tasks=True)

    (entry,) = hass.config_entries.async_entries(DOMAIN)
    assert entry.state is ConfigEntryState.LOADED
    assert entry.unique_id == M8_SERIAL
    pv3 = er.async_get(hass).async_get_entity_id("sensor", DOMAIN, f"{M8_SERIAL}_pv3_voltage")
    if "pv3_voltage" in MODEL_KEYS[model]:
        assert state_of(hass, "pv3_voltage", M8_SERIAL).state == M8_STATES["pv3_voltage"]
    else:
        assert pv3 is None

    issue = ir.async_get(hass).async_get_issue(DOMAIN, f"untested_model_{entry.entry_id}")
    assert issue is not None
    assert issue.severity is ir.IssueSeverity.WARNING
    assert not issue.is_fixable
    assert issue.config_entry_id == entry.entry_id
    assert issue.translation_key == "untested_model"
    assert issue.translation_placeholders is not None
    url = issue.translation_placeholders["url"]
    parts = urlsplit(url)
    assert f"{parts.scheme}://{parts.netloc}{parts.path}" == "https://github.com/funkadelic/ha-delta-m-series/issues/new"
    version = json.loads((COMPONENT / "manifest.json").read_text(encoding="utf-8"))["version"]
    assert parse_qs(parts.query) == {
        "template": ["inverter_report.yml"],
        "title": [f"Inverter report: {model}"],
        "model": [model],
        "integration-version": [version],
    }
    for private in (M8_SERIAL, "7890", M8_ADDRESS):
        assert private not in url
    translations = json.loads((COMPONENT / "translations" / "en.json").read_text(encoding="utf-8"))
    assert "{url}" in translations["issues"]["untested_model"]["description"]


async def test_tested_models_raise_no_issue(hass: HomeAssistant, fake_inverter: FakeInverter) -> None:
    """An M4 is a tested model, so setup raises nothing."""
    await setup_entry(hass)
    assert not [issue for issue in ir.async_get(hass).issues if issue[0] == DOMAIN]


async def test_removing_the_entry_removes_its_issue(hass: HomeAssistant, fake_m8: FakeInverter) -> None:
    """The issue is linked to its entry, so removing the entry clears it."""
    entry = await setup_entry(hass, address=M8_ADDRESS, model="M10-TL-US")
    issue_id = f"untested_model_{entry.entry_id}"
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is not None
    await hass.config_entries.async_remove(entry.entry_id)
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None


async def test_diagnostics_of_an_untested_model_hold_no_serial_or_address(
    hass: HomeAssistant, fake_m8: FakeInverter, hass_client: ClientSessionGenerator
) -> None:
    """People attach the file to a public report."""
    entry = await setup_entry(hass, address=M8_ADDRESS, model="M6-TL-US")
    data = await get_diagnostics_for_config_entry(hass, hass_client, entry)
    assert data["model"] == "M6-TL-US"
    assert M8_SERIAL not in str(data)
    assert M8_ADDRESS not in str(data)
