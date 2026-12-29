"""Which Hub a remote belongs to when more than one lists it.

A remote is paired with one Hub, but the Hub it was paired with before may go on listing it:
nothing tells that Hub when it was off or out of range. Each Hub is a config entry, and in Home
Assistant a device belongs to one entry, so the entries agree here on one owner per remote: the
Hub that heard it last. The others give it no device and no entities. When the owner changes, the
remote's device and entities move to the new entry with their names, history and automations, and
a repair offers to unpair the remote from the Hub it left.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from datetime import datetime, timedelta
import logging
from typing import TYPE_CHECKING, Final

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr, entity_registry as er, issue_registry as ir
from homeassistant.util import dt as dt_util
from homeassistant.util.hass_dict import HassKey

from .const import DOMAIN, ISSUE_REMOTE_ON_TWO_HUBS
from .repairs import DATA_ENTRY_ID, DATA_REMOTE_ID, entry_issue_id

if TYPE_CHECKING:
    from .coordinator import HarmonyNgCoordinator

_LOGGER = logging.getLogger(__name__)

HEARD_MARGIN: Final = timedelta(seconds=5)
"""How much later another Hub must have heard a remote: the times come in whole seconds."""
HEARD_RECENTLY: Final = timedelta(minutes=10)
"""How recently, while it is not known when the owner did: a Hub that restarted has heard none."""

DATA_OWNERS: HassKey[RemoteOwners] = HassKey(f"{DOMAIN}_remote_owners")


@callback
def async_get_owners(hass: HomeAssistant) -> RemoteOwners:
    """Return the owners, one object for every Hub."""
    if DATA_OWNERS not in hass.data:
        hass.data[DATA_OWNERS] = RemoteOwners(hass)
    return hass.data[DATA_OWNERS]


class RemoteOwners:
    """The owner of each remote that reports its unit id, by config entry."""

    def __init__(self, hass: HomeAssistant) -> None:
        """Start without any Hub."""
        self.hass = hass
        self._coordinators: dict[str, HarmonyNgCoordinator] = {}
        self._owners: dict[str, str] = {}
        self._heard: dict[tuple[str, str], datetime] = {}
        self._moving: set[str] = set()

    @callback
    def async_add(self, coordinator: HarmonyNgCoordinator) -> Callable[[], None]:
        """Take part with a Hub that is set up; returns the callback for its unload."""
        entry_id = coordinator.config_entry.entry_id
        self._coordinators[entry_id] = coordinator
        self.async_check(coordinator.remote_ids())

        @callback
        def remove() -> None:
            self._coordinators.pop(entry_id, None)
            for remote_id in coordinator.remote_ids():
                self._refresh_issue(entry_id, remote_id, None)

        return remove

    def coordinator(self, entry_id: str) -> HarmonyNgCoordinator | None:
        """Return the coordinator of a loaded entry."""
        return self._coordinators.get(entry_id)

    @callback
    def async_heard(self, entry_id: str, remote_id: str, when: datetime) -> None:
        """Note that a Hub heard a remote. An older time than the known one changes nothing."""
        known = self._heard.get((entry_id, remote_id))
        if known is None or when > known:
            self._heard[entry_id, remote_id] = when

    def owns(self, entry_id: str, remote_id: str) -> bool:
        """Return whether the entry shows the remote. While it moves, none does."""
        return remote_id not in self._moving and self._owner(remote_id) in (None, entry_id)

    def keeps(self, entry_id: str, remote_id: str) -> bool:
        """Return whether a remote's device stays although its Hub dropped it: it moves on."""
        return remote_id in self._moving or (
            self._owner(remote_id) == entry_id
            and any(entry_id != other.config_entry.entry_id for other in self._listing(remote_id))
        )

    def left(self, entry_id: str, remote_id: str) -> bool:
        """Return whether a Hub still lists a remote that another Hub has heard since."""
        owner = self._owner(remote_id)
        listing = {other.config_entry.entry_id for other in self._listing(remote_id)}
        if owner is None or owner == entry_id or not {owner, entry_id} <= listing:
            return False
        heard = self._heard.get((owner, remote_id))
        before = self._heard.get((entry_id, remote_id))
        return heard is not None and (before is None or heard > before)

    @callback
    def async_entry_removed(self, entry_id: str) -> None:
        """Hand the remotes of a deleted entry to a Hub that lists them."""
        self._heard = {key: when for key, when in self._heard.items() if key[0] != entry_id}
        self.async_check({r for other in self._coordinators.values() for r in other.remote_ids()})

    @callback
    def async_check(self, remote_ids: Iterable[str]) -> None:
        """Give each remote to the Hub that heard it last, and keep the repairs in step."""
        for remote_id in sorted(remote_ids):
            if remote_id in self._moving:
                # Checked again once it has moved
                continue
            listing = self._listing(remote_id)
            if not listing:
                self._owners.pop(remote_id, None)
            else:
                owner = self._owner(remote_id)
                target = self._target(remote_id, owner, listing)
                if target is not None and target != owner:
                    self._change(remote_id, owner, target)
            for entry_id in self._coordinators:
                self._refresh_issue(entry_id, remote_id, self._owner(remote_id))

    def _listing(self, remote_id: str) -> list[HarmonyNgCoordinator]:
        return [c for c in self._coordinators.values() if c.remote_slots(remote_id)]

    def _owner(self, remote_id: str) -> str | None:
        """Return the owner's entry id: the entry that has the remote's device, at first."""
        if (owner := self._owners.get(remote_id)) is not None:
            return owner
        entity_registry = er.async_get(self.hass)
        # Until 1.0.1 every Hub that listed a remote made a device for it, and only the first
        # got its entities: that one is the remote's
        devices = [
            device
            for device in dr.async_get(self.hass).async_get_devices(
                identifiers={(DOMAIN, remote_id)}
            )
            if device.config_entry_id is not None
        ]
        if not devices:
            return None
        device = max(
            devices,
            key=lambda device: len(
                er.async_entries_for_device(
                    entity_registry, device.id, include_disabled_entities=True
                )
            ),
        )
        self._owners[remote_id] = device.config_entry_id
        return device.config_entry_id

    def _target(
        self, remote_id: str, owner: str | None, listing: list[HarmonyNgCoordinator]
    ) -> str | None:
        """Return the entry a remote should belong to."""

        def heard(entry_id: str) -> datetime | None:
            return self._heard.get((entry_id, remote_id))

        never = dt_util.utc_from_timestamp(0)
        best = max(
            (coordinator.config_entry.entry_id for coordinator in listing),
            key=lambda entry_id: heard(entry_id) or never,
        )
        if owner is None or self.hass.config_entries.async_get_entry(owner) is None:
            return best
        loaded = self._coordinators.get(owner)
        if loaded is not None and loaded.data.rf.running and not loaded.remote_slots(remote_id):
            # Unpaired there
            return best
        newest = heard(best)
        if best == owner or newest is None:
            return owner
        if (known := heard(owner)) is None:
            return best if dt_util.utcnow() - newest < HEARD_RECENTLY else owner
        return best if newest > known + HEARD_MARGIN else owner

    @callback
    def _change(self, remote_id: str, owner: str | None, target: str) -> None:
        if owner is None:
            self._owners[remote_id] = target
            return
        self._moving.add(remote_id)
        self.hass.async_create_task(
            self._async_move(remote_id, owner, target), f"{DOMAIN} move remote", eager_start=True
        )

    async def _async_move(self, remote_id: str, owner: str, target: str) -> None:
        """Move a remote's device and entities from one entry to another."""
        try:
            if (source := self._coordinators.get(owner)) is not None:
                # An entity is live in one entry at a time
                await source.async_release_remote(remote_id)
            if (coordinator := self._coordinators.get(target)) is not None:
                self._move_registry(remote_id, owner, coordinator)
                self._owners[remote_id] = target
        finally:
            self._moving.discard(remote_id)
        for other in list(self._coordinators.values()):
            # The new owner adds the entities; the old one does if the new one is gone by now
            other.async_update_listeners()
        self.async_check((remote_id,))

    @callback
    def _move_registry(self, remote_id: str, owner: str, target: HarmonyNgCoordinator) -> None:
        device_registry = dr.async_get(self.hass)
        entity_registry = er.async_get(self.hass)
        identifier = (DOMAIN, remote_id)
        entry_id = target.config_entry.entry_id
        device = device_registry.async_get_device_by_identifier(identifier, owner)
        if device is None:
            return
        # The device a release before 1.1.0 made for the same remote
        if (double := device_registry.async_get_device_by_identifier(identifier, entry_id)) is not (
            None
        ):
            device_registry.async_remove_device(double.id)
        # The entities first: a device that moves takes those of its old entry out of the registry
        for entity in er.async_entries_for_device(
            entity_registry, device.id, include_disabled_entities=True
        ):
            if entity.config_entry_id == owner:
                entity_registry.async_update_entity(entity.entity_id, config_entry_id=entry_id)
        hub = device_registry.async_get_device_by_identifier((DOMAIN, target.hub_id), entry_id)
        device_registry.async_update_device(
            device.id,
            new_config_entry_id=entry_id,
            via_device_id=hub.id if hub is not None else None,
        )
        _LOGGER.info(
            "%s is now with %s, which heard it last",
            device.name_by_user or device.name,
            target.config_entry.title,
        )

    @callback
    def _refresh_issue(self, entry_id: str, remote_id: str, owner: str | None) -> None:
        """Raise or clear the repair of a Hub that lists a remote it no longer has."""
        issue_id = entry_issue_id(f"{ISSUE_REMOTE_ON_TWO_HUBS}_{remote_id}", entry_id)
        with ir.async_refresh_issues(
            self.hass, DOMAIN, issue_ids=[issue_id], config_entry_id=entry_id
        ):
            if owner is None or not self.left(entry_id, remote_id):
                return
            device = dr.async_get(self.hass).async_get_device_by_identifier(
                (DOMAIN, remote_id), owner
            )
            name = (device.name_by_user or device.name) if device is not None else None
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                issue_id,
                config_entry_id=entry_id,
                data={DATA_ENTRY_ID: entry_id, DATA_REMOTE_ID: remote_id},
                is_fixable=True,
                severity=ir.IssueSeverity.WARNING,
                translation_key=ISSUE_REMOTE_ON_TWO_HUBS,
                translation_placeholders={
                    "name": self._coordinators[entry_id].config_entry.title,
                    "owner": self._coordinators[owner].config_entry.title,
                    "remote": name or remote_id,
                },
            )
