"""One remote that two Hubs list: it belongs to the Hub that heard it last (owners.py)."""

from __future__ import annotations

from collections.abc import Generator
from datetime import timedelta
from typing import Any
from unittest.mock import patch

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import MockConfigEntry, async_capture_events
from pytest_homeassistant.components.repairs import process_repair_fix_flow, start_repair_fix_flow
from pytest_homeassistant.typing import ClientSessionGenerator

from custom_components.harmony_ng import async_remove_config_entry_device
from custom_components.harmony_ng.const import CONF_TOKEN, DOMAIN, ISSUE_REMOTE_ON_TWO_HUBS
from custom_components.harmony_ng.owners import DATA_OWNERS
from custom_components.harmony_ng.pyharmonyng import HarmonyNgAuthError, Snapshot
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_HOST, CONF_PORT, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er, issue_registry as ir
from homeassistant.setup import async_setup_component

from .conftest import HUB_ID, REMOTE_ID, FakeTransport, get_issue
from .pyharmonyng.conftest import load_json

HUB_B = "20140101120000-000099"
BATTERY = "sensor.harmony_ultimate_battery"
ISSUE = f"{ISSUE_REMOTE_ON_TWO_HUBS}_{REMOTE_ID}"
NEVER = -1
DAYS = 3 * 86400


def rf_status(
    last_seen: int | None, *, listed: bool = True, remote_id: str | None = REMOTE_ID, slot: int = 1
) -> dict[str, Any]:
    """Return an RF status that lists the remote, heard `last_seen` seconds ago."""
    status = load_json("snapshot")["rf_status"]
    empty = {"active": False, "remote_id": None}
    remote = status["slots"][0]
    link = {**remote["link"], "last_seen_s": last_seen}
    if last_seen is None:
        del link["last_seen_s"]
    remote = {**remote, "remote_id": remote_id, "link": link, "slot": slot, "active": True}
    status["slots"] = [
        remote if listed and number == slot else {**empty, "slot": number} for number in (1, 2)
    ]
    return status


class Hub:
    """A Hub: its config entry and its fake transport."""

    def __init__(self, hub_id: str, title: str, host: str) -> None:
        self.transport = FakeTransport()
        self.hub_id = hub_id
        self.entry = MockConfigEntry(
            domain=DOMAIN,
            unique_id=hub_id,
            title=title,
            data={CONF_HOST: host, CONF_PORT: 8089, CONF_TOKEN: None},
            version=1,
            minor_version=2,
        )
        self.lists(NEVER, listed=False)

    def lists(self, last_seen: int | None, **kwargs: Any) -> None:
        """Set what the Hub says when Home Assistant connects."""
        data = load_json("snapshot")
        data["hub"]["hub_id"] = self.hub_id
        data["rf_status"] = rf_status(last_seen, **kwargs)
        self.transport.snapshot = Snapshot.from_json(data)

    async def set_up(self, hass: HomeAssistant) -> None:
        if self.entry.entry_id not in {e.entry_id for e in hass.config_entries.async_entries()}:
            self.entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(self.entry.entry_id)
        await hass.async_block_till_done()

    async def push(self, hass: HomeAssistant, last_seen: int | None, **kwargs: Any) -> None:
        """Send an RF status event."""
        status = rf_status(last_seen, **kwargs)
        self.transport.push({**status, "type": "rf_status", "seq": 90, "ts": 1})
        await hass.async_block_till_done()

    async def key(self, hass: HomeAssistant, slot: int = 1) -> None:
        """Press a key of a remote."""
        self.transport.push(
            {"type": "button", "slot": slot, "button": "Mute", "action": "press",
             "source": "elite_rf", "seq": 91, "ts": 1}
        )  # fmt: skip
        await hass.async_block_till_done()


@pytest.fixture
def hubs() -> Generator[tuple[Hub, Hub]]:
    """Two Hubs, not set up."""
    pair = (
        Hub(HUB_ID, "Living Room Hub", "192.0.2.10"),
        Hub(HUB_B, "Bedroom Hub", "192.0.2.11"),
    )
    transports = {hub.entry.entry_id: hub.transport for hub in pair}
    with patch(
        "custom_components.harmony_ng.build_transport",
        side_effect=lambda _hass, entry: transports[entry.entry_id],
    ):
        yield pair


def devices(hass: HomeAssistant) -> list[dr.DeviceEntry]:
    """Return every device of the remote."""
    return dr.async_get(hass).async_get_devices(identifiers={(DOMAIN, REMOTE_ID)})


def entities(hass: HomeAssistant, hub: Hub) -> set[str]:
    """Return the registered entities of the remote that belong to a Hub's entry."""
    entries = er.async_entries_for_config_entry(er.async_get(hass), hub.entry.entry_id)
    return {e.entity_id for e in entries if e.unique_id.startswith(REMOTE_ID)}


def assert_only_with(hass: HomeAssistant, hub: Hub, other: Hub, battery: str = "87") -> None:
    """Assert that the remote is one device with live entities, all of one Hub."""
    (device,) = devices(hass)
    assert device.config_entry_id == hub.entry.entry_id
    parent = dr.async_get(hass).async_get(device.via_device_id)
    assert parent is not None
    assert parent.identifiers == {(DOMAIN, hub.hub_id)}
    assert len(entities(hass, hub)) >= 7
    assert not entities(hass, other)
    assert hass.states.get(BATTERY).state == battery


async def test_the_other_hub_shows_nothing(hass: HomeAssistant, hubs: tuple[Hub, Hub]) -> None:
    """Hub B lists a remote it has not heard since its restart: no second device."""
    a, b = hubs
    a.lists(2)
    b.lists(NEVER)
    await a.set_up(hass)
    await b.set_up(hass)
    assert_only_with(hass, a, b)
    issue = get_issue(hass, ISSUE, b.entry)
    assert issue is not None
    assert issue.translation_placeholders == {
        "name": "Bedroom Hub",
        "owner": "Living Room Hub",
        "remote": "Harmony Ultimate",
    }
    assert get_issue(hass, ISSUE, a.entry) is None


async def test_the_hub_that_heard_it_last_has_it(
    hass: HomeAssistant, hubs: tuple[Hub, Hub]
) -> None:
    """Whichever Hub is set up first."""
    a, b = hubs
    a.lists(DAYS)
    b.lists(2)
    await a.set_up(hass)
    assert_only_with(hass, a, b)
    await b.set_up(hass)
    assert_only_with(hass, b, a)


async def test_a_remote_paired_with_another_hub_moves(
    hass: HomeAssistant,
    hubs: tuple[Hub, Hub],
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Its device and entities keep what the user set, a disabled entity too."""
    a, b = hubs
    a.lists(2)
    await a.set_up(hass)
    await b.set_up(hass)
    (before,) = devices(hass)
    dr.async_get(hass).async_update_device(before.id, name_by_user="Sofa remote")
    registry = er.async_get(hass)
    registry.async_update_entity(BATTERY, name="Charge", new_entity_id="sensor.sofa_charge")
    await hass.async_block_till_done()
    ids = {e: registry.async_get(e).id for e in entities(hass, a)}
    assert any(registry.async_get(entity_id).disabled for entity_id in ids)

    changes = async_capture_events(hass, er.EVENT_ENTITY_REGISTRY_UPDATED)
    freezer.tick(timedelta(minutes=30))
    await b.push(hass, 1, slot=2)
    # Moved, not removed and registered again
    assert {change.data["action"] for change in changes} == {"update"}
    (device,) = devices(hass)
    assert device.id == before.id
    assert device.name_by_user == "Sofa remote"
    assert device.config_entry_id == b.entry.entry_id
    assert {e: registry.async_get(e).id for e in entities(hass, b)} == ids
    assert not entities(hass, a)
    assert registry.async_get("sensor.sofa_charge").name == "Charge"
    assert hass.states.get("sensor.sofa_charge").state == "87"
    # The entities read Hub B now: what Hub A still says changes nothing
    a.transport.drop()
    await hass.async_block_till_done()
    assert hass.states.get("sensor.sofa_charge").state == "87"
    b.transport.drop()
    await hass.async_block_till_done()
    assert hass.states.get("sensor.sofa_charge").state == STATE_UNAVAILABLE
    assert "does not generate unique IDs" not in caplog.text

    # And back, by a key: the Hub sends no RF status for one
    a.transport.restore()
    b.transport.restore()
    freezer.tick(timedelta(minutes=30))
    await a.key(hass)
    (device,) = devices(hass)
    assert device.config_entry_id == a.entry.entry_id
    assert entities(hass, a) == set(ids)
    assert hass.states.get("sensor.sofa_charge").state == "87"


async def test_a_restart_of_a_hub_moves_nothing(
    hass: HomeAssistant, hubs: tuple[Hub, Hub], freezer: FrozenDateTimeFactory
) -> None:
    a, b = hubs
    a.lists(2)
    b.lists(DAYS)
    await a.set_up(hass)
    await b.set_up(hass)
    freezer.tick(timedelta(hours=1))
    a.transport.drop()
    await b.push(hass, DAYS + 3600)
    a.lists(NEVER)
    a.transport.restore()
    await a.push(hass, NEVER)
    assert_only_with(hass, a, b)


async def test_heard_by_both_within_seconds(hass: HomeAssistant, hubs: tuple[Hub, Hub]) -> None:
    """The times come in whole seconds: too close to tell, so nothing moves and no repair."""
    a, b = hubs
    a.lists(4)
    b.lists(1)
    await a.set_up(hass)
    await b.set_up(hass)
    assert_only_with(hass, a, b)
    assert get_issue(hass, ISSUE, a.entry) is None
    assert get_issue(hass, ISSUE, b.entry) is None


async def test_an_owner_that_has_heard_nothing_yet(
    hass: HomeAssistant, hubs: tuple[Hub, Hub]
) -> None:
    """Home Assistant and Hub A restarted: only a remote heard just now goes to Hub B."""
    a, b = hubs
    a.lists(NEVER)
    b.lists(DAYS)
    await a.set_up(hass)
    await b.set_up(hass)
    assert_only_with(hass, a, b)
    assert get_issue(hass, ISSUE, b.entry) is None
    await b.push(hass, 5)
    assert_only_with(hass, b, a)


async def test_firmware_without_last_seen(hass: HomeAssistant, hubs: tuple[Hub, Hub]) -> None:
    """Hubs that do not tell when: the first one keeps it, until a key says where it is."""
    a, b = hubs
    a.lists(None)
    b.lists(None)
    await a.set_up(hass)
    await b.set_up(hass)
    assert_only_with(hass, a, b)
    await b.key(hass)
    assert_only_with(hass, b, a)


async def test_the_owner_is_not_loaded(
    hass: HomeAssistant, hubs: tuple[Hub, Hub], freezer: FrozenDateTimeFactory
) -> None:
    """Hub A is off: the remote stays its own, until Hub B hears it."""
    a, b = hubs
    a.lists(2)
    await a.set_up(hass)
    assert await hass.config_entries.async_unload(a.entry.entry_id)
    b.lists(DAYS)
    await b.set_up(hass)
    assert entities(hass, a)
    assert not entities(hass, b)
    freezer.tick(timedelta(minutes=30))
    await b.push(hass, 1)
    assert_only_with(hass, b, a)
    a.lists(NEVER)
    await a.set_up(hass)
    assert_only_with(hass, b, a)


async def test_unpaired_from_the_owner(hass: HomeAssistant, hubs: tuple[Hub, Hub]) -> None:
    """Hub A drops the remote: its device goes to Hub B, which lists it too."""
    a, b = hubs
    a.lists(2)
    b.lists(DAYS)
    await a.set_up(hass)
    await b.set_up(hass)
    (before,) = devices(hass)
    await a.push(hass, NEVER, listed=False)
    assert_only_with(hass, b, a)
    assert devices(hass)[0].id == before.id
    assert get_issue(hass, ISSUE, b.entry) is None
    # And from the last one: gone
    await b.push(hass, NEVER, listed=False)
    assert not devices(hass)


async def test_the_rf_service_of_the_owner_restarts(
    hass: HomeAssistant, hubs: tuple[Hub, Hub]
) -> None:
    """No slots while the service is down: that is no unpairing."""
    a, b = hubs
    a.lists(2)
    b.lists(DAYS)
    await a.set_up(hass)
    await b.set_up(hass)
    status = {**rf_status(NEVER, listed=False), "running": False}
    a.transport.push({**status, "type": "rf_status", "seq": 90, "ts": 1})
    await hass.async_block_till_done()
    assert devices(hass)[0].config_entry_id == a.entry.entry_id
    await a.push(hass, NEVER)
    assert_only_with(hass, a, b)


async def test_the_owner_is_deleted(hass: HomeAssistant, hubs: tuple[Hub, Hub]) -> None:
    a, b = hubs
    a.lists(2)
    b.lists(DAYS)
    await a.set_up(hass)
    await b.set_up(hass)
    (before,) = devices(hass)
    await hass.config_entries.async_remove(a.entry.entry_id)
    await hass.async_block_till_done()
    assert_only_with(hass, b, a)
    assert devices(hass)[0].id == before.id


@pytest.mark.parametrize("goes", [False, True])
async def test_events_during_the_move(
    hass: HomeAssistant, hubs: tuple[Hub, Hub], freezer: FrozenDateTimeFactory, goes: bool
) -> None:
    """An event of the old Hub neither adds nor removes; if the new one goes, the old one has it."""
    a, b = hubs
    a.lists(2)
    await a.set_up(hass)
    await b.set_up(hass)
    coordinator = a.entry.runtime_data.coordinator
    release = coordinator.async_release_remote

    async def slow_release(remote_id: str) -> None:
        await release(remote_id)
        a.transport.push({**rf_status(NEVER), "type": "rf_status", "seq": 92, "ts": 1})
        if goes:
            assert await hass.config_entries.async_unload(b.entry.entry_id)

    freezer.tick(timedelta(minutes=30))
    with patch.object(coordinator, "async_release_remote", slow_release):
        await b.push(hass, 1)
    assert_only_with(hass, *((a, b) if goes else (b, a)))
    if not goes:
        # Hub B's entities, not Hub A's
        b.transport.drop()
        await hass.async_block_till_done()
        assert hass.states.get(BATTERY).state == STATE_UNAVAILABLE


@pytest.mark.parametrize("moved", [False, True])
async def test_the_second_device_of_older_releases(
    hass: HomeAssistant, hubs: tuple[Hub, Hub], freezer: FrozenDateTimeFactory, moved: bool
) -> None:
    """Until 1.0.1 Hub B got a device too, with the entities Hub A did not have."""
    a, b = hubs
    a.lists(2)
    await a.set_up(hass)
    (first,) = devices(hass)
    b.entry.add_to_hass(hass)
    second = dr.async_get(hass).async_get_or_create(
        config_entry_id=b.entry.entry_id, identifiers={(DOMAIN, REMOTE_ID)}, name="Second"
    )
    er.async_get(hass).async_get_or_create(
        "sensor", DOMAIN, f"{REMOTE_ID}_old", config_entry=b.entry, device_id=second.id
    )
    # Home Assistant starts with both in its registry
    assert await hass.config_entries.async_unload(a.entry.entry_id)
    del hass.data[DATA_OWNERS]
    if moved:
        freezer.tick(timedelta(days=1))
        a.lists(86400)
    b.lists(1 if moved else DAYS)
    await b.set_up(hass)
    await a.set_up(hass)
    assert_only_with(hass, *((b, a) if moved else (a, b)))
    assert devices(hass)[0].id == first.id


async def test_the_id_arrives_on_the_other_hub(hass: HomeAssistant, hubs: tuple[Hub, Hub]) -> None:
    """Hub B had a device by slot for it: that one goes, the remote's own moves there or stays."""
    a, b = hubs
    a.lists(2)
    b.lists(NEVER, remote_id=None)
    await a.set_up(hass)
    await b.set_up(hass)
    registry = dr.async_get(hass)
    fallback = (DOMAIN, f"{HUB_B}:slot1")
    assert registry.async_get_device_by_identifier(fallback, b.entry.entry_id) is not None
    await b.push(hass, DAYS)
    assert registry.async_get_device_by_identifier(fallback, b.entry.entry_id) is None
    assert_only_with(hass, a, b)


async def test_the_stale_device_can_be_deleted(hass: HomeAssistant, hubs: tuple[Hub, Hub]) -> None:
    a, b = hubs
    a.lists(2)
    b.lists(DAYS)
    await a.set_up(hass)
    await b.set_up(hass)
    (device,) = devices(hass)
    assert await async_remove_config_entry_device(hass, a.entry, device) is False
    assert await async_remove_config_entry_device(hass, b.entry, device) is True


async def test_repair_unpairs(
    hass: HomeAssistant, hubs: tuple[Hub, Hub], hass_client: ClientSessionGenerator
) -> None:
    """After a question, in the slot the remote has on the Hub it left."""
    assert await async_setup_component(hass, "repairs", {})
    a, b = hubs
    a.lists(2)
    b.lists(DAYS, slot=2)
    await a.set_up(hass)
    await b.set_up(hass)
    issue = get_issue(hass, ISSUE, b.entry)
    assert issue is not None
    assert issue.is_fixable
    client = await hass_client()
    flow = await start_repair_fix_flow(client, DOMAIN, issue.issue_id)
    assert flow["step_id"] == "confirm"
    assert flow["description_placeholders"]["owner"] == "Living Room Hub"
    assert not b.transport.commands()

    b.transport.errors["rf_unpair"] = HarmonyNgAuthError("admin role required")
    result = await process_repair_fix_flow(client, flow["flow_id"], {})
    assert result["errors"] == {"base": "unpair_failed"}
    assert result["description_placeholders"]["error"] == "admin role required"
    assert get_issue(hass, ISSUE, b.entry) is not None

    del b.transport.errors["rf_unpair"]
    result = await process_repair_fix_flow(client, flow["flow_id"], {})
    assert result["type"] == "create_entry"
    assert b.transport.commands()[-1] == ("rf_unpair", (2,))
    assert not a.transport.commands()
    await b.push(hass, NEVER, listed=False)
    assert get_issue(hass, ISSUE, b.entry) is None
    assert_only_with(hass, a, b)


async def test_repair_does_not_unpair_a_remote_that_came_back(
    hass: HomeAssistant,
    hubs: tuple[Hub, Hub],
    hass_client: ClientSessionGenerator,
    freezer: FrozenDateTimeFactory,
) -> None:
    assert await async_setup_component(hass, "repairs", {})
    a, b = hubs
    a.lists(2)
    b.lists(DAYS)
    await a.set_up(hass)
    await b.set_up(hass)
    issue = get_issue(hass, ISSUE, b.entry)
    assert issue is not None
    client = await hass_client()
    flow = await start_repair_fix_flow(client, DOMAIN, issue.issue_id)
    freezer.tick(timedelta(minutes=5))
    await b.key(hass)
    assert get_issue(hass, ISSUE, b.entry) is None
    # The other way round now
    assert get_issue(hass, ISSUE, a.entry) is not None
    result = await process_repair_fix_flow(client, flow["flow_id"], {})
    assert result["type"] == "create_entry"
    assert not b.transport.commands()


async def test_repair_while_the_hub_is_not_loaded(
    hass: HomeAssistant, hubs: tuple[Hub, Hub], hass_client: ClientSessionGenerator
) -> None:
    assert await async_setup_component(hass, "repairs", {})
    a, b = hubs
    a.lists(2)
    b.lists(DAYS)
    await a.set_up(hass)
    await b.set_up(hass)
    issue = get_issue(hass, ISSUE, b.entry)
    assert issue is not None
    client = await hass_client()
    flow = await start_repair_fix_flow(client, DOMAIN, issue.issue_id)
    assert await hass.config_entries.async_unload(b.entry.entry_id)
    assert b.entry.state is ConfigEntryState.NOT_LOADED
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue.issue_id) is None
    result = await process_repair_fix_flow(client, flow["flow_id"], {})
    assert result["reason"] == "not_loaded"
