"""Tests for setup, unload and device removal."""

from __future__ import annotations

from unittest.mock import patch

import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.harmony_ng import async_remove_config_entry_device, build_transport
from custom_components.harmony_ng.const import (
    CONF_TOKEN,
    DOMAIN,
    ISSUE_FIRMWARE_TOO_OLD,
    ISSUE_LEGACY_ENABLED,
    SERVICE_ACTIVITY_CANCEL,
)
from custom_components.harmony_ng.pyharmonyng import (
    HarmonyNgAuthError,
    HarmonyNgConnectionError,
    HarmonyNgUnsupportedError,
    Snapshot,
)
from custom_components.harmony_ng.transport.api import ApiTransport
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import ATTR_DEVICE_ID, CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr

from .conftest import HUB_ID, REMOTE_ID, FakeTransport, get_issue
from .pyharmonyng.conftest import load_json


async def test_setup_and_unload(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_transport: FakeTransport
) -> None:
    entry = init_integration
    assert entry.state is ConfigEntryState.LOADED
    assert [c[0] for c in fake_transport.calls if c[0] != "update_check"] == [
        "connect",
        "fetch_activities",
        "fetch_inventory",
    ]
    device_registry = dr.async_get(hass)
    hub = device_registry.async_get_device_by_identifier((DOMAIN, HUB_ID), entry.entry_id)
    assert hub is not None
    assert hub.serial_number == HUB_ID
    assert hub.sw_version == "2.2.0"
    assert hub.configuration_url == "http://192.0.2.10:8089"
    remote = device_registry.async_get_device_by_identifier((DOMAIN, REMOTE_ID), entry.entry_id)
    assert remote is not None
    assert remote.via_device_id == hub.id
    assert remote.model == "Harmony Ultimate"

    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.NOT_LOADED
    assert fake_transport.calls[-1] == ("disconnect", ())


async def test_setup_retries_when_unreachable(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, fake_transport: FakeTransport
) -> None:
    fake_transport.connect_error = HarmonyNgConnectionError("refused")
    mock_config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    assert mock_config_entry.state is ConfigEntryState.SETUP_RETRY


async def test_setup_starts_reauth(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, fake_transport: FakeTransport
) -> None:
    fake_transport.connect_error = HarmonyNgAuthError("bad token")
    mock_config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_config_entry.state is ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert [flow["context"]["source"] for flow in flows] == ["reauth"]


async def test_setup_old_firmware_raises_issue(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, fake_transport: FakeTransport
) -> None:
    fake_transport.connect_error = HarmonyNgUnsupportedError("API version 1 is below 2")
    mock_config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    assert mock_config_entry.state is ConfigEntryState.SETUP_RETRY
    issue = get_issue(hass, ISSUE_FIRMWARE_TOO_OLD)
    assert issue is not None
    assert issue.translation_placeholders == {
        "name": "Living Room Hub",
        "error": "API version 1 is below 2",
    }


async def test_setup_hub_mismatch(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, fake_transport: FakeTransport
) -> None:
    other = load_json("snapshot")
    other["hub"]["hub_id"] = "20140101120000-000009"
    fake_transport.snapshot = Snapshot.from_json(other)
    mock_config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    assert mock_config_entry.state is ConfigEntryState.SETUP_RETRY
    assert fake_transport.calls[-1] == ("disconnect", ())


async def test_legacy_issue_follows_the_hub(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, fake_transport: FakeTransport
) -> None:
    legacy = load_json("snapshot")
    legacy["hub"]["legacy_enabled"] = True
    fake_transport.snapshot = Snapshot.from_json(legacy)
    mock_config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    assert get_issue(hass, ISSUE_LEGACY_ENABLED) is not None

    fake_transport.restore(Snapshot.from_json(load_json("snapshot")))
    await hass.async_block_till_done()
    assert get_issue(hass, ISSUE_LEGACY_ENABLED) is None


async def test_every_hub_has_its_own_repairs(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, caplog: pytest.LogCaptureFixture
) -> None:
    """Two Hubs with the same problem: two repairs, and one Hub's end leaves the other's."""
    other_entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="20140101120000-000009",
        title="Bedroom Hub",
        data={CONF_HOST: "192.0.2.11", CONF_PORT: 8089, CONF_TOKEN: None},
        version=1,
        minor_version=2,
    )
    entries = (mock_config_entry, other_entry)
    transports = {}
    for entry in entries:
        data = load_json("snapshot")
        data["hub"] |= {"hub_id": entry.unique_id, "legacy_enabled": True}
        transports[entry.entry_id] = FakeTransport()
        transports[entry.entry_id].snapshot = Snapshot.from_json(data)
        entry.add_to_hass(hass)
    with patch(
        "custom_components.harmony_ng.build_transport",
        side_effect=lambda _hass, entry: transports[entry.entry_id],
    ):
        # Sets up both entries of the domain
        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()
    for entry in entries:
        assert entry.state is ConfigEntryState.LOADED
        issue = get_issue(hass, ISSUE_LEGACY_ENABLED, entry)
        assert issue is not None
        assert issue.config_entry_id == entry.entry_id
        assert issue.translation_key == ISSUE_LEGACY_ENABLED
        assert issue.translation_placeholders == {"name": entry.title}
    assert "issue ids must be unique" not in caplog.text

    data["hub"]["legacy_enabled"] = False
    transports[other_entry.entry_id].restore(Snapshot.from_json(data))
    await hass.async_block_till_done()
    assert get_issue(hass, ISSUE_LEGACY_ENABLED, other_entry) is None
    assert get_issue(hass, ISSUE_LEGACY_ENABLED, mock_config_entry) is not None


async def test_nothing_deprecated_is_used(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_transport: FakeTransport,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Home Assistant logs a custom integration's use of what it is about to remove."""
    # Set up here, not in a fixture: caplog's text has only what the test itself logs
    mock_config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_config_entry.state is ConfigEntryState.LOADED
    hub = dr.async_get(hass).async_get_device_by_identifier(
        (DOMAIN, HUB_ID), mock_config_entry.entry_id
    )
    assert hub is not None
    await hass.services.async_call(
        DOMAIN, SERVICE_ACTIVITY_CANCEL, {ATTR_DEVICE_ID: hub.id}, blocking=True
    )
    assert "will stop working in Home Assistant" not in caplog.text


async def test_remove_device(hass: HomeAssistant, init_integration: MockConfigEntry) -> None:
    entry = init_integration
    device_registry = dr.async_get(hass)
    hub = device_registry.async_get_device_by_identifier((DOMAIN, HUB_ID), entry.entry_id)
    remote = device_registry.async_get_device_by_identifier((DOMAIN, REMOTE_ID), entry.entry_id)
    assert hub is not None and remote is not None
    assert await async_remove_config_entry_device(hass, entry, hub) is False
    assert await async_remove_config_entry_device(hass, entry, remote) is False
    stale = device_registry.async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(DOMAIN, f"{HUB_ID}:slot2")}
    )
    assert await async_remove_config_entry_device(hass, entry, stale) is True


async def test_build_transport(hass: HomeAssistant, mock_config_entry: MockConfigEntry) -> None:
    mock_config_entry.add_to_hass(hass)
    transport = build_transport(hass, mock_config_entry)
    assert isinstance(transport, ApiTransport)
    assert transport.client.base_url == "http://192.0.2.10:8089"
