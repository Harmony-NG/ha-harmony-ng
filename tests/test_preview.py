"""The preview of an export: what the Hub and the remotes will show (options flow)."""

from __future__ import annotations

from custom_components.harmony_ng.export import (
    GROUPED_GROUP,
    KIND_BUTTON,
    Catalog,
    ExportCommand,
    ExportDevice,
    LeftOut,
)
from custom_components.harmony_ng.preview import LEAVING, REMOTES, describe_export
from custom_components.harmony_ng.pyharmonyng import Device, HaCommand

INSTANCE = "8a0c5bd3e2c14b8f9d7e6a5b4c3d2e1f"


def command(key: str, label: str, entity_id: str = "light.lamp") -> ExportCommand:
    domain = entity_id.split(".", maxsplit=1)[0]
    return ExportCommand(
        key=key,
        name=label,
        label=label,
        kind=KIND_BUTTON,
        command_class="action",
        entity_id=entity_id,
        domain=domain,
        service="turn_on",
    )


def device(
    key: str,
    name: str,
    *labels: str,
    group: str = "light",
    area: str | None = None,
    state: bool = False,
) -> ExportDevice:
    return ExportDevice(
        key=key,
        name=name,
        group=group,
        area=area,
        commands=tuple(command(label.casefold(), label) for label in labels),
        state=state,
    )


def held(
    key: str, name: str, *keys: str, exported: bool = True, gone: tuple[str, ...] = ()
) -> Device:
    """A `HomeAssistant` device the Hub holds, with exported commands `keys`."""
    return Device(
        id=f"id-{key}",
        name=name,
        type="HomeAssistant",
        manufacturer="",
        model="",
        control_port=0,
        commands=(),
        ha_key=key,
        ha_exported=exported,
        ha_commands=tuple(
            HaCommand(key=k, name=k, label=k.title(), exported=k not in gone) for k in keys
        ),
    )


def catalog(*devices: ExportDevice, left_out: tuple[LeftOut, ...] = ()) -> Catalog:
    return Catalog(instance=INSTANCE, name="Casa", devices=devices, left_out=left_out)


def sections(text: str) -> dict[str, str]:
    """The preview's sections by title."""
    found = {}
    for part in text.split("\n\n**"):
        title, _, body = part.lstrip("*").partition("**")
        found[title.split(":")[0]] = body
    return found


def test_devices_as_the_hub_will_show_them() -> None:
    """Name, area, kind, state and commands by label; an actions device has no state."""
    text = describe_export(
        catalog(
            device("a", "Living lights", "On", "Off", area="Living room", state=True),
            device("b", "Fan", "Speed +", group="fan"),
            device("c", "Actions Living room", "Dinner", "Movie", group=GROUPED_GROUP,
                   area="Living room"),
        ),
        [],
    )  # fmt: skip
    assert text.startswith("**On the Hub: 3 devices**\n\n")
    assert "- **Living lights** (Living room, light, reports its state): On, Off\n" in text
    assert "- **Fan** (no area, fan, no state): Speed +\n" in text
    assert "- **Actions Living room** (Living room, actions): Dinner, Movie\n" in text
    assert text.endswith(f"**Remotes**\n\n{REMOTES}")
    assert "**Left out**" not in text


def test_changes_against_the_hub() -> None:
    """New, renamed, back, commands gained and lost, devices leaving."""
    text = describe_export(
        catalog(
            device("new", "Kettle", "On"),
            device("renamed", "Switch Pedonale", "Toggle"),
            device("back", "Lamp", "On"),
            device("area", "Actions", "Dinner", "Party", group=GROUPED_GROUP),
            device("same", "Fan", "Toggle"),
        ),
        [
            held("renamed", "Shelly 1 Gen4 - Pedonale Switch Pedonale", "toggle"),
            held("back", "Lamp", "on", exported=False, gone=("on",)),
            held("area", "Scenes", "dinner", "movie"),
            held("same", "Fan", "toggle"),
            held("gone", "Old lamp", "on"),
            held("long_gone", "Older lamp", exported=False),
            Device("9", "TV", "IR", "", "", 1, ("PowerOn",)),
        ],
    )
    changes = sections(text)["Changes on the Hub"]
    assert changes.split("\n") == (
        [
            "",
            "",
            "- New: **Kettle**",
            "- Renamed: **Switch Pedonale** (was: Shelly 1 Gen4 - Pedonale Switch Pedonale)",
            "- Back in the export: **Lamp**",
            "- **Lamp** gets On",
            "- Renamed: **Actions** (was: Scenes)",
            "- **Actions** gets Party",
            "- **Actions** loses Movie",
            "- Leaves the export: **Old lamp**",
            "",
            LEAVING,
        ]
    )


def test_no_change() -> None:
    text = describe_export(catalog(device("a", "Fan", "Toggle")), [held("a", "Fan", "toggle")])
    assert "**Changes on the Hub**\n\nNo device or command is added, renamed or taken out." in text
    assert LEAVING not in text


def test_an_empty_export() -> None:
    """Nothing chosen: what the Hub holds leaves."""
    text = describe_export(catalog(), [held("a", "Fan", "toggle")])
    assert text.startswith("**On the Hub**\n\nNo Home Assistant device: nothing is exported.")
    assert "- Leaves the export: **Fan**\n\n" + LEAVING in text


def test_left_out_as_warnings() -> None:
    text = describe_export(catalog(left_out=(LeftOut("cover.bare", "offers no command"),)), [])
    assert "**Left out**\n\n- cover.bare: offers no command\n\n**Remotes**" in text


def test_hub_not_read_or_another_instance() -> None:
    text = describe_export(catalog(device("a", "Fan", "Toggle")), None)
    assert "The Hub's devices could not be read" in text
    text = describe_export(catalog(), [held("a", "Fan")], other_instance="Other home")
    assert "export of another Home Assistant (Other home)" in text
    assert "Leaves the export" not in text


def test_markdown_in_names_is_shown_as_text() -> None:
    text = describe_export(
        catalog(device("a", "*Lamp* [1]_x", "On|Off")), [held("a", "<b>#old</b>", "on|off")]
    )
    assert r"- **\*Lamp\* \[1\]\_x** (no area, light, no state): On\|Off" in text
    assert r"(was: \<b\>\#old\</b\>)" in text
