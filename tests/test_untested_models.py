"""Untested models are set up like an M8 and ask their owner for a report."""

import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir

from custom_components.delta_m_series.const import CONF_KEY, CONF_MODEL, DOMAIN

from .captured import M8_SERIAL, M8_STATES
from .conftest import M8_ADDRESS, FakeInverter, inject_advert, setup_entry, state_of

COMPONENT = Path(__file__).parent.parent / "custom_components" / "delta_m_series"


@pytest.mark.parametrize("model", ["M10-4-TL-US"])
async def test_an_untested_model_is_set_up_and_asks_for_a_report(hass: HomeAssistant, fake_m8: FakeInverter, model: str) -> None:
    """A discovered untested model reads the M8 list and raises one issue whose link holds no identity."""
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
    assert state_of(hass, "pv3_voltage", M8_SERIAL).state == M8_STATES["pv3_voltage"]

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
