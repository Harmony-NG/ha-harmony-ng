"""The preview of an export: what the Hub and the remotes will show, before it is saved.

Built from the catalog as it would be sent (`HaBridge.build`) and the `HomeAssistant`
devices the Hub holds now (API.md 12.3, from `GET /api/inventory`). The options flow
shows it as markdown in the description of its `export_preview` step.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
import re
from typing import Final

from .export import GROUPED_GROUP, Catalog, ExportDevice
from .pyharmonyng import Device

KINDS: Final = {
    "climate": "climate",
    "cover": "cover",
    "fan": "fan",
    "input_boolean": "switch",
    "light": "light",
    "media_player": "media player",
    "switch": "switch",
    GROUPED_GROUP: "actions",
}
LEAVING: Final = (
    "What leaves the export is removed from the Hub, or kept there as not exported while a key, "
    "a screen button, an activity, a power sequence or a Combined device uses it."
)
REMOTES: Final = (
    "A touchscreen remote with firmware 4.1 or newer lists these devices under Home Assistant, "
    "after a sync. Their commands can also be bound to keys and screen buttons in the Hub's web "
    "app (Remotes); those work on every remote."
)

_MARKDOWN = re.compile(r"([\\`*_\[\]<>|~#])")


def _md(text: str) -> str:
    """Return `text` with the characters markdown would read escaped."""
    return _MARKDOWN.sub(r"\\\1", text)


def _names(labels: Iterable[str]) -> str:
    return ", ".join(_md(label) for label in labels)


def describe_export(
    catalog: Catalog,
    hub_devices: Sequence[Device] | None,
    *,
    other_instance: str | None = None,
) -> str:
    """Return the preview of `catalog` as markdown.

    Args:
        catalog: the catalog as it would be sent.
        hub_devices: the Hub's devices now (only its `HomeAssistant` devices are
            compared), None when they could not be read.
        other_instance: the name of another Home Assistant whose export the Hub holds;
            it refuses this one (12.2, `409`) and its devices are not compared.
    """
    sections = [_devices(catalog), _changes(catalog, hub_devices, other_instance)]
    if catalog.left_out:
        sections.append(
            "\n".join(
                [
                    "**Left out**",
                    "",
                    *(f"- {_md(left.entity)}: {_md(left.reason)}" for left in catalog.left_out),
                ]
            )
        )
    sections.append(f"**Remotes**\n\n{REMOTES}")
    return "\n\n".join(sections)


def _devices(catalog: Catalog) -> str:
    if not catalog.devices:
        return "**On the Hub**\n\nNo Home Assistant device: nothing is exported."
    count = len(catalog.devices)
    lines = [f"**On the Hub: {count} device{'s' if count != 1 else ''}**", ""]
    lines.extend(_device(device) for device in catalog.devices)
    return "\n".join(lines)


def _device(device: ExportDevice) -> str:
    parts = [
        _md(device.area) if device.area else "no area",
        KINDS.get(device.group, _md(device.group)),
    ]
    if device.group != GROUPED_GROUP:
        parts.append("reports its state" if device.state else "no state")
    labels = _names(command.label for command in device.commands)
    return f"- **{_md(device.name)}** ({', '.join(parts)}): {labels}"


def _changes(
    catalog: Catalog, hub_devices: Sequence[Device] | None, other_instance: str | None
) -> str:
    title = "**Changes on the Hub**\n"
    if other_instance is not None:
        return (
            f"{title}\nThe Hub holds the export of another Home Assistant "
            f"({_md(other_instance)}) and refuses this one until it is forgotten there."
        )
    if hub_devices is None:
        return f"{title}\nThe Hub's devices could not be read, so the changes are not known."
    held = {device.ha_key: device for device in hub_devices if device.ha_key is not None}
    lines: list[str] = []
    leaving = False
    for device in catalog.devices:
        name = f"**{_md(device.name)}**"
        stored = held.get(device.key)
        if stored is None:
            lines.append(f"- New: {name}")
            continue
        if not stored.ha_exported:
            lines.append(f"- Back in the export: {name}")
        if stored.name != device.name:
            lines.append(f"- Renamed: {name} (was: {_md(stored.name)})")
        exported = {command.key: command for command in stored.ha_commands if command.exported}
        keys = {command.key for command in device.commands}
        added = [command.label for command in device.commands if command.key not in exported]
        dropped = [command.label for key, command in exported.items() if key not in keys]
        if added:
            lines.append(f"- {name} gets {_names(added)}")
        if dropped:
            lines.append(f"- {name} loses {_names(dropped)}")
            leaving = True
    keys = {device.key for device in catalog.devices}
    for key, stored in held.items():
        if stored.ha_exported and key not in keys:
            lines.append(f"- Leaves the export: **{_md(stored.name)}**")
            leaving = True
    if not lines:
        return f"{title}\nNo device or command is added, renamed or taken out."
    if leaving:
        # A paragraph of its own, not a continuation of the last item
        lines.extend(("", LEAVING))
    return "\n".join([title, *lines])
