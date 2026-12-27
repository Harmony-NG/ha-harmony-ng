"""Device state reports (Harmony-NG docs/API.md 13.4, roadmap 4.1).

The mapping from Home Assistant state to a report entry, then the reporter end to end:
the real transport against the fake bridge Hub, which answers as 13.4 says.
"""

from __future__ import annotations

import asyncio
from collections.abc import Generator
from dataclasses import replace
from typing import Any
from unittest.mock import patch

import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.harmony_ng.const import (
    CONF_EXPORT,
    CONF_STATE_ENTITIES,
    CONF_TOKEN,
    DOMAIN,
    ISSUE_STATE_REPORTS_REFUSED,
)
from custom_components.harmony_ng.diagnostics import async_get_config_entry_diagnostics
from custom_components.harmony_ng.export import ExportDevice
from custom_components.harmony_ng.pyharmonyng import HarmonyNgConnectionError
from custom_components.harmony_ng.report import StateReporter, report_text, state_entry
from homeassistant.components.media_player import MediaPlayerEntityFeature
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant, ServiceCall, State
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er, issue_registry as ir
from homeassistant.util import color as color_util
from homeassistant.util.unit_system import US_CUSTOMARY_SYSTEM

from .bridge_hub import ADMIN_TOKEN, USER_TOKEN, FakeBridgeHub
from .conftest import HUB_ID, FakeTransport
from .test_bridge import OTHER, later, until
from .test_export import AC, add, build, climate_offer

TV = "70321456"
SOUNDBAR = "70321457"


# The mapping (13.4)


def test_media_player_entry() -> None:
    """Power by the closed list; input, volume, muted, playing and app from the attributes."""
    state = State(
        "media_player.tv",
        "playing",
        {
            "source": "HDMI 2",
            "volume_level": 0.35,
            "is_volume_muted": False,
            "app_name": "Netflix",
            "media_title": "Ignored when there is an app",
        },
    )
    assert state_entry("3", state) == {
        "device": "3",
        "available": True,
        "power": "on",
        "input": "HDMI 2",
        "volume": 0.35,
        "muted": False,
        "playing": "playing",
        "app": "Netflix",
    }


@pytest.mark.parametrize(
    ("value", "power"),
    [
        ("standby", "off"),
        ("off", "off"),
        ("idle", "on"),
        ("paused", "on"),
        ("on", "on"),
        ("buffering", "on"),
        ("unknown", "unknown"),
        ("open", "unknown"),
    ],
)
def test_power(value: str, power: str) -> None:
    """Only the closed list maps; anything else is unknown, never invented."""
    assert state_entry("3", State("media_player.tv", value))["power"] == power


def test_unavailable_and_missing() -> None:
    """Unavailable or gone: available false, power unknown (rule 2)."""
    gone = {"device": "3", "available": False, "power": "unknown"}
    assert state_entry("3", State("light.a", "unavailable")) == gone
    assert state_entry("3", None) == gone


def test_text_fields() -> None:
    """Control characters out; cut to the byte limit on a character boundary; empty is null."""
    assert report_text("Net\x00flix\x85", 32) == "Netflix"
    assert report_text("é" * 20, 32) == "é" * 16
    assert report_text("€€€€€€€€€€€", 32) == "€" * 10
    assert report_text("  \x01 ", 32) is None
    assert report_text(3, 32) is None
    # A lone surrogate (text an integration decoded badly) is no UTF-8
    assert report_text("ab\udcff", 32) == "ab"
    assert state_entry("3", State("media_player.tv", "on", {"media_title": "\udcff"})) == {
        "device": "3",
        "available": True,
        "power": "on",
    }
    state = State("media_player.tv", "on", {"media_title": "x" * 40, "source": ""})
    entry = state_entry("3", state)
    assert entry["app"] == "x" * 32
    assert "input" not in entry


def test_unknown_values_are_left_out() -> None:
    """A value out of range or of the wrong type is not sent: the Hub would reject the entry."""
    state = State(
        "media_player.tv",
        "on",
        {"volume_level": 1.5, "is_volume_muted": "no", "source": "<HDMI>"},
    )
    assert state_entry("3", state) == {
        "device": "3",
        "available": True,
        "power": "on",
        "input": "<HDMI>",
    }


def test_exported_input_must_be_an_option() -> None:
    """12.2: an exported device's input is one of its select's options, or null."""
    state = State("media_player.tv", "on", {"source": "HDMI 3"})
    assert state_entry("3", state, inputs=("HDMI 1", "HDMI 3"))["input"] == "HDMI 3"
    assert "input" not in state_entry("3", state, inputs=("HDMI 1",))
    assert "input" not in state_entry("3", state, inputs=())
    # As the catalog sent the option, spaces kept; not one the Hub refuses as text
    spaced = State("media_player.tv", "on", {"source": " HDMI 1 "})
    assert state_entry("3", spaced, inputs=(" HDMI 1 ",))["input"] == " HDMI 1 "
    c1 = State("media_player.tv", "on", {"source": "HDMI\x85"})
    assert "input" not in state_entry("3", c1, inputs=("HDMI\x85",))


@pytest.mark.parametrize(
    ("attributes", "fields"),
    [
        ({"color_mode": "color_temp", "color_temp_kelvin": 2000}, {"color_temp": 0}),
        ({"color_mode": "color_temp", "color_temp_kelvin": 2700}, {"color_temp": 0.156}),
        ({"color_mode": "color_temp", "color_temp_kelvin": 6500}, {"color_temp": 1}),
        # A light at the end of its range, told in mireds: a few kelvin past it
        ({"color_mode": "color_temp", "color_temp_kelvin": 6535}, {"color_temp": 1}),
        ({"color_mode": "color_temp", "color_temp_kelvin": 1996}, {"color_temp": 0}),
        # Home Assistant gives an hs_color for a white too: the mode decides
        (
            {"color_mode": "color_temp", "color_temp_kelvin": 4250, "hs_color": (27.0, 40.1)},
            {"color_temp": 0.5},
        ),
        ({"color_mode": "color_temp", "color_temp_kelvin": None}, {}),
        (
            {"color_mode": "color_temp", "color_temp_kelvin": 3000, "min_color_temp_kelvin": None},
            {},
        ),
        ({"color_mode": "hs", "hs_color": (273.6, 100)}, {"hue": 0.76}),
        ({"color_mode": "xy", "hs_color": (0, 100)}, {"hue": 0}),
        # and a light on a colour may keep telling the white it had
        (
            {"color_mode": "xy", "hs_color": (120.0, 100), "color_temp_kelvin": 2700},
            {"hue": 0.333},
        ),
        ({"color_mode": "rgb", "hs_color": [360, 80]}, {"hue": 1}),
        ({"color_mode": "rgbw", "hs_color": (120.0, 100.0)}, {"hue": 0.333}),
        ({"color_mode": "rgbww", "hs_color": (240.0, 100.0)}, {"hue": 0.667}),
        # No saturation: a white, which has no hue
        ({"color_mode": "rgb", "hs_color": (0.0, 0.0)}, {}),
        ({"color_mode": "rgb", "hs_color": None}, {}),
        ({"color_mode": "rgb", "hs_color": (400, 100)}, {}),
        ({"color_mode": "white"}, {}),
        ({"color_mode": "brightness"}, {}),
        ({"color_mode": None, "hs_color": None, "color_temp_kelvin": None}, {}),
    ],
)
def test_a_lights_white_or_colour(attributes: dict[str, Any], fields: dict[str, Any]) -> None:
    """13.4: the one the colour mode names, never both, and only to a Hub that takes them."""
    own = {
        "supported_color_modes": ["color_temp", "xy"],
        "min_color_temp_kelvin": 2000,
        "max_color_temp_kelvin": 6500,
    }
    state = State("light.a", "on", {"brightness": 255, **own, **attributes})
    bare = {"device": "3", "available": True, "power": "on", "level": 1}
    assert state_entry("3", state, light_color=True) == bare | fields
    assert state_entry("3", state) == bare


@pytest.mark.parametrize("kelvin", [2000, 2700, 4000, 6500])
@pytest.mark.parametrize("mode", ["hs", "xy", "rgb", "rgbw", "rgbww"])
def test_a_mixed_white_comes_back(mode: str, kelvin: int) -> None:
    """A light with only colours: the white Home Assistant mixes is told as that white (13.4)."""
    hs = color_util.color_temperature_to_hs(kelvin)
    rgb = color_util.color_hs_to_RGB(*hs)
    # The colour such a light shows in each mode, as `LightEntity` works out its `hs_color`
    if mode == "xy":
        hs = color_util.color_xy_to_hs(*color_util.color_hs_to_xy(*hs))
    elif mode == "rgb":
        hs = color_util.color_RGB_to_hs(*rgb)
    elif mode == "rgbw":
        hs = color_util.color_RGB_to_hs(
            *color_util.color_rgbw_to_rgb(*color_util.color_rgb_to_rgbw(*rgb))
        )
    elif mode == "rgbww":
        mixed = color_util.color_temperature_to_rgbww(kelvin, 255, 2000, 6535)
        hs = color_util.color_RGB_to_hs(*color_util.color_rgbww_to_rgb(*mixed, 2000, 6535))
    entry = state_entry("3", strip(hs, mode), light_color=True)
    assert "hue" not in entry
    assert entry["color_temp"] == pytest.approx((kelvin - 2000) / 4500, abs=0.02)


def strip(hs: tuple[float, float], mode: str = "rgb") -> State:
    """Return a light that has only colours."""
    return State(
        "light.strip", "on", {"supported_color_modes": [mode], "color_mode": mode, "hs_color": hs}
    )


@pytest.mark.parametrize(
    ("hs", "fields"),
    [
        # As white as it gets, and a little past the coldest white
        ((0, 0), {"color_temp": 0.996}),
        # Near a white
        ((28.4, 62), {"color_temp": 0.182}),
        # As far from one as a colour that is not pale may be, and just too far
        ((25, 70), {"color_temp": 0.118}),
        ((26, 80), {"hue": 0.072}),
        # A pale colour may be further from one: WLED's warm white, a light orange, a light yellow
        ((40.421, 37.255), {"color_temp": 0.46}),
        ((37, 50), {"color_temp": 0.311}),
        ((54, 19.608), {"color_temp": 0.742}),
        # Pale, and as far from a white as it may be
        ((43, 40), {"color_temp": 0.451}),
        # Closer to a white than that, but not pale
        ((37, 51), {"hue": 0.103}),
        # Pale, and just too far from a white
        ((44, 40), {"hue": 0.122}),
        ((60, 37), {"hue": 0.167}),
        ((210, 15), {"hue": 0.583}),
        # The pale colours Home Assistant offers for a light
        ((219, 50), {"hue": 0.608}),
        ((277, 41), {"hue": 0.769}),
        ((307.423, 38.039), {"hue": 0.854}),
        ((400, 50), {}),
        ((30, 101), {}),
        ((30, None), {}),
        ((30,), {}),
        ((None, None), {}),
    ],
)
def test_a_colour_or_a_mixed_white(hs: tuple[Any, ...], fields: dict[str, Any]) -> None:
    """Only a colour close to a mixed white is told as one, a pale one less close."""
    entry = state_entry("3", strip(hs), light_color=True)  # type: ignore[arg-type]
    assert {key: entry[key] for key in ("color_temp", "hue") if key in entry} == fields


@pytest.mark.parametrize("mode", ["rgb", "xy"])
def test_no_hue_of_the_color_slider_is_a_white(mode: str) -> None:
    """The Color slider sends full saturation: its knob must not jump to White.

    A light that works in xy comes closest to one: Home Assistant rounds its colour.
    """
    for step in range(1001):
        if mode == "xy":
            hs = color_util.color_xy_to_hs(*color_util.color_hs_to_xy(step * 0.36, 100))
        else:
            hs = color_util.color_RGB_to_hs(*color_util.color_hs_to_RGB(step * 0.36, 100))
        entry = state_entry("3", strip(hs, mode), light_color=True)
        assert "hue" in entry, step
        assert "color_temp" not in entry, step


@pytest.mark.parametrize("brightness", [3, 13, 128, 255])
def test_a_dimmed_rgbww_white_is_no_hue(brightness: int) -> None:
    """With only its white channels on, a light is in white, however dim (13.4)."""
    for kelvin in range(2000, 6501, 50):
        channels = color_util.color_temperature_to_rgbww(kelvin, brightness, 2000, 6535)
        hs = color_util.color_RGB_to_hs(*color_util.color_rgbww_to_rgb(*channels, 2000, 6535))
        light = strip(hs, "rgbww")
        state = State("light.strip", "on", {**light.attributes, "rgbww_color": channels})
        entry = state_entry("3", state, light_color=True)
        assert "color_temp" in entry, kelvin
        assert "hue" not in entry, kelvin
    # One of its colours on: the colour tells again
    red = State(
        "light.strip", "on", {**strip((0, 100), "rgbww").attributes, "rgbww_color": (9, 0, 0, 0, 0)}
    )
    assert state_entry("3", red, light_color=True)["hue"] == 0


@pytest.fixture
def ac(hass: HomeAssistant) -> ExportDevice:
    """An exported air conditioner: 17 to 30 °C."""
    entity = add(hass, "climate.ac", features=AC, capabilities=climate_offer(), state="cool")
    return build(hass, entity).devices[0]


@pytest.mark.parametrize(
    ("value", "attributes", "fields"),
    [
        (
            "cool",
            {"temperature": 23.5, "current_temperature": 25.26, "fan_mode": "Turbo"},
            {
                "power": "on",
                "level": 0.5,
                "temperature": 25.3,
                "mode": "Cool",
                "fan_mode": "Turbo",
            },
        ),
        # Off, and still telling its target
        ("off", {"temperature": 17}, {"power": "off", "level": 0, "mode": "Off"}),
        ("fan_only", {"temperature": 30}, {"power": "on", "level": 1, "mode": "Fan only"}),
        # A mode and a speed that are no option
        ("auto", {"fan_mode": "high"}, {"power": "on"}),
        ("unknown", {"temperature": 18.3}, {"power": "unknown", "level": 0.1}),
        # One out of the range is at its end
        ("heat", {"temperature": 16.5}, {"power": "on", "level": 0, "mode": "Heat"}),
        ("heat", {"temperature": 86}, {"power": "on", "level": 1, "mode": "Heat"}),
        # No target, or none that is a number
        ("heat", {"temperature": None, "target_temp_low": 19}, {"power": "on", "mode": "Heat"}),
        (
            "heat",
            {"temperature": "21", "current_temperature": float("nan"), "fan_mode": ["low"]},
            {"power": "on", "mode": "Heat"},
        ),
        (
            "heat",
            {"temperature": True, "current_temperature": 1e9},
            {"power": "on", "mode": "Heat"},
        ),
        # In another unit than the catalog's, for the moment it takes to send a new one
        (
            "heat",
            {"temperature": 70, "current_temperature": 71, "temperature_unit": "°F"},
            {"power": "on", "mode": "Heat"},
        ),
    ],
)
def test_a_climate_entity(
    ac: ExportDevice, value: str, attributes: dict[str, Any], fields: dict[str, Any]
) -> None:
    """13.4: the target in the slider's range, the options as the catalog has them, the room."""
    state = State("climate.ac", value, attributes)
    bare = {"device": "3", "available": True}
    assert state_entry("3", state, climate=ac) == bare | fields
    # A plain Hub device, as an air conditioner sent infrared: its power alone
    assert state_entry("3", state) == bare | {"power": fields["power"]}


@pytest.mark.parametrize(
    ("own_step", "unit", "shown", "reported"),
    [
        # 70, 73, 75 and 68 °F: what it was set to, 21, 23, 24 and 20 °C
        (1, "°C", 21.1, 21),
        (1, "°C", 22.8, 23),
        (1, "°C", 23.9, 24),
        (None, "°C", 21.1, 21),
        # 71 °F, with steps of half a degree
        (None, "°C", 21.7, 21.5),
        (1, "°C", 20, 20),
        # 72.3 °F: no whole degree, so no thermostat in Fahrenheit rounded it
        (1, "°C", 22.4, 22.4),
        # One that has tenths of its own can be at 21.1
        (0.1, "°C", 21.1, 21.1),
        (1, "°F", 71.1, 71.1),
        # Its lowest, 45 °F, is out of the range
        (1, "°C", 7.2, 8),
    ],
)
def test_the_step_a_thermostat_in_fahrenheit_was_set_to(
    hass: HomeAssistant, own_step: float | None, unit: str, shown: float, reported: float
) -> None:
    """From 21.1 a remote's "-" would send 21 again, which comes back as 21.1."""
    if unit == "°F":
        hass.config.units = US_CUSTOMARY_SYSTEM
    limits = {"min_temp": 45, "max_temp": 95} if unit == "°F" else {"min_temp": 7.2, "max_temp": 35}
    offer = climate_offer(**limits, target_temp_step=own_step)
    entity = add(hass, "climate.b", features=AC, capabilities=offer, state="heat")
    device = build(hass, entity).devices[0]
    target = device.command("temperature")
    assert target is not None and target.range is not None
    low, high = target.range
    attributes = {"temperature": shown, "target_temp_step": own_step, "temperature_unit": unit}
    entry = state_entry("3", State("climate.b", "heat", attributes), climate=device)
    assert entry["level"] == pytest.approx((reported - low) / (high - low), abs=0.0006)


def test_a_fan_speed_the_hub_refuses(hass: HomeAssistant) -> None:
    """The Hub takes a control character past U+007F in an option, but in no report (13.4)."""
    speed = "low\x85"
    offer = climate_offer(fan_modes=["auto", speed])
    entity = add(hass, "climate.b", features=AC, capabilities=offer, state="cool")
    device = build(hass, entity).devices[0]
    fan = device.command("fan_mode")
    assert fan is not None
    assert speed in fan.options
    for value, reported in (("auto", True), (speed, False)):
        state = State("climate.b", "cool", {"fan_mode": value})
        assert ("fan_mode" in state_entry("3", state, climate=device)) is reported


def test_a_climate_entity_with_fewer_commands(hass: HomeAssistant) -> None:
    """No field without its command: the Hub has no range, unit or options to read it by."""
    entity = add(hass, "climate.b", capabilities={"hvac_modes": ["off", "heat"]}, state="heat")
    state = State(
        "climate.b", "heat", {"temperature": 20, "current_temperature": 21, "fan_mode": "auto"}
    )
    assert state_entry("3", state, climate=build(hass, entity).devices[0]) == {
        "device": "3",
        "available": True,
        "power": "on",
        "mode": "Heat",
    }


def test_levels() -> None:
    """Lights, fans and covers report a level from 0 to 1."""
    assert state_entry("1", State("light.a", "on", {"brightness": 51}))["level"] == 0.2
    assert "level" not in state_entry("1", State("light.a", "off", {"brightness": None}))
    assert state_entry("1", State("fan.a", "on", {"percentage": 40}))["level"] == 0.4
    cover = state_entry("1", State("cover.a", "open", {"current_position": 70}))
    assert (cover["power"], cover["level"]) == ("unknown", 0.7)
    assert state_entry("1", State("switch.a", "on")) == {
        "device": "1",
        "available": True,
        "power": "on",
    }


# The reporter against the fake Hub


def plain_ha_device(hub: FakeBridgeHub, device_id: str) -> None:
    """Give a plain Hub device the state source ha, as the user does on the Hub."""
    for device in hub.plain_devices:
        if device["id"] == device_id:
            device["stateSource"] = "ha"


async def set_up(
    hass: HomeAssistant,
    hub: FakeBridgeHub,
    *,
    mapping: dict[str, er.RegistryEntry] | None = None,
    exported: tuple[er.RegistryEntry, ...] = (),
    token: str | None = ADMIN_TOKEN,
) -> MockConfigEntry:
    options: dict[str, Any] = {}
    if exported:
        options[CONF_EXPORT] = [e.id for e in exported]
    if mapping:
        options[CONF_STATE_ENTITIES] = {device: e.id for device, e in mapping.items()}
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=HUB_ID,
        title="Living Room Hub",
        data={CONF_HOST: hub.host, CONF_PORT: hub.port, CONF_TOKEN: token},
        options=options,
        version=1,
        minor_version=2,
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def reporter(entry: MockConfigEntry) -> StateReporter:
    return entry.runtime_data.reporter


def accepted(hub: FakeBridgeHub) -> list[dict[str, Any]]:
    """Return the reports the fake Hub accepted."""
    return [
        r["report"]
        for r, a in zip(hub.reports, hub.report_answers, strict=True)
        if a.get("ok") is True
    ]


async def answered(entry: MockConfigEntry, hub: FakeBridgeHub, count: int) -> None:
    """Wait until the Hub answered `count` reports and the integration read the last answer."""
    await until(
        lambda: (
            len(hub.report_answers) >= count
            and reporter(entry).last_answer is not None
            and not reporter(entry)._sending
            and reporter(entry).seq >= count
        )
    )


def issue(hass: HomeAssistant) -> ir.IssueEntry | None:
    return ir.async_get(hass).async_get_issue(DOMAIN, ISSUE_STATE_REPORTS_REFUSED)


@pytest.fixture
def clock() -> Generator[list[float]]:
    """The reporter's monotonic clock, moved by hand with the Home Assistant timers."""
    now = [1000.0]
    with patch("custom_components.harmony_ng.report.monotonic", lambda: now[0]):
        yield now


@pytest.fixture
def tv(hass: HomeAssistant) -> er.RegistryEntry:
    entity = add(hass, "media_player.tv", name="TV", state="playing")
    hass.states.async_set("media_player.tv", "playing", {"source": "HDMI 2", "volume_level": 0.4})
    return entity


async def test_nothing_without_the_capability_or_a_source(
    hass: HomeAssistant, tv: er.RegistryEntry, socket_enabled: None
) -> None:
    """No capability: no report whatever is mapped. No source: no report, no timer."""
    hub = FakeBridgeHub(reports=False)
    plain_ha_device(hub, TV)
    await hub.start()
    try:
        entry = await set_up(hass, hub, mapping={TV: tv})
        later(hass, 40)
        await hass.async_block_till_done()
        assert hub.reports == []
        assert reporter(entry)._unsub_timer is None
        await hass.config_entries.async_unload(entry.entry_id)
    finally:
        await hub.close()


async def test_no_source_no_report(hass: HomeAssistant, bridge_hub: FakeBridgeHub) -> None:
    entry = await set_up(hass, bridge_hub)
    later(hass, 40)
    await hass.async_block_till_done()
    assert bridge_hub.reports == []
    assert reporter(entry)._unsub_timer is None
    await hass.config_entries.async_unload(entry.entry_id)


async def test_a_plain_device(
    hass: HomeAssistant, bridge_hub: FakeBridgeHub, tv: er.RegistryEntry, clock: list[float]
) -> None:
    """At connect, after a change (gathered for 2 s), and every 30 s; one report, all devices."""
    plain_ha_device(bridge_hub, TV)
    entry = await set_up(hass, bridge_hub, mapping={TV: tv})
    await answered(entry, bridge_hub, 1)
    (first,) = accepted(bridge_hub)
    assert (first["reporter"], first["seq"]) == ("ha", 1)
    assert first["session"] == reporter(entry).session
    assert first["states"] == [
        {
            "device": TV,
            "available": True,
            "power": "on",
            "input": "HDMI 2",
            "volume": 0.4,
            "playing": "playing",
        }
    ]
    assert bridge_hub.reports[0]["via"] == "ws"
    clock[0] += 5
    hass.states.async_set("media_player.tv", "standby")
    await hass.async_block_till_done()
    later(hass, 1)
    await hass.async_block_till_done()
    assert len(accepted(bridge_hub)) == 1
    bridge_hub.last_report_at = None
    later(hass, 2.1)
    await answered(entry, bridge_hub, 2)
    second = accepted(bridge_hub)[1]
    assert (second["seq"], second["states"][0]["power"]) == (2, "off")
    # Nothing changes: the heartbeat
    bridge_hub.last_report_at = None
    clock[0] += 31
    later(hass, 30.5)
    await until(lambda: len(accepted(bridge_hub)) == 3)
    assert accepted(bridge_hub)[2]["seq"] == 3
    await hass.config_entries.async_unload(entry.entry_id)


async def test_at_most_one_report_a_second(
    hass: HomeAssistant, bridge_hub: FakeBridgeHub, tv: er.RegistryEntry, clock: list[float]
) -> None:
    """A report due sooner than a second after the last waits for it."""
    plain_ha_device(bridge_hub, TV)
    entry = await set_up(hass, bridge_hub, mapping={TV: tv})
    await answered(entry, bridge_hub, 1)
    clock[0] += 0.4
    bridge_hub.last_report_at = None
    reporter(entry).async_connected()
    later(hass, 0.1)
    await hass.async_block_till_done()
    assert len(bridge_hub.reports) == 1
    clock[0] += 0.6
    later(hass, 0.7)
    await until(lambda: len(accepted(bridge_hub)) == 2)
    await hass.config_entries.async_unload(entry.entry_id)


async def test_an_exported_device_after_its_catalog(
    hass: HomeAssistant, bridge_hub: FakeBridgeHub
) -> None:
    """12.5: the catalog marks it `state: true`; its report goes on the bridge after the ack."""
    lamp = add(
        hass, "light.lamp", name="Lamp", capabilities={"supported_color_modes": ["brightness"]}
    )
    hass.states.async_set("light.lamp", "on", {"brightness": 128})
    entry = await set_up(hass, bridge_hub, exported=(lamp,))
    await until(lambda: accepted(bridge_hub))
    (catalog,) = bridge_hub.catalogs
    assert catalog["devices"][0]["state"] is True
    order = [
        a["action"] for a in bridge_hub.actions if a["action"] in ("ha_catalog", "device_state")
    ]
    assert order[:2] == ["ha_catalog", "device_state"]
    device_id = bridge_hub.ha_devices[lamp.id]["id"]
    (report,) = accepted(bridge_hub)
    assert report["states"] == [
        {"device": device_id, "available": True, "power": "on", "level": 0.502}
    ]
    assert bridge_hub.report_answers[0]["rejected"] == []
    await hass.config_entries.async_unload(entry.entry_id)


async def test_our_instance_stored_and_nothing_exported(
    hass: HomeAssistant, bridge_hub: FakeBridgeHub, tv: er.RegistryEntry
) -> None:
    """13.4: with our instance stored, only the bridge may report: an empty catalog goes first."""
    plain_ha_device(bridge_hub, TV)
    with patch("homeassistant.helpers.instance_id.async_get", return_value="ab" * 16):
        bridge_hub.instance, bridge_hub.instance_name = "ab" * 16, "Home"
        bridge_hub._refresh_snapshot()
        entry = await set_up(hass, bridge_hub, mapping={TV: tv})
        await until(lambda: accepted(bridge_hub))
    assert bridge_hub.catalogs[0]["devices"] == []
    assert bridge_hub.report_answers[-1]["ok"] is True
    assert all(a.get("code") != 403 for a in bridge_hub.report_answers)
    await hass.config_entries.async_unload(entry.entry_id)


async def test_a_forget_is_not_undone(
    hass: HomeAssistant, bridge_hub: FakeBridgeHub, tv: er.RegistryEntry
) -> None:
    """With no instance stored any admin reports (13.4): no empty catalog takes the place again."""
    plain_ha_device(bridge_hub, TV)
    with patch("homeassistant.helpers.instance_id.async_get", return_value="ab" * 16):
        bridge_hub.instance, bridge_hub.instance_name = "ab" * 16, "Home"
        bridge_hub._refresh_snapshot()
        entry = await set_up(hass, bridge_hub, mapping={TV: tv})
        await until(lambda: accepted(bridge_hub))
        assert len(bridge_hub.catalogs) == 1
        bridge_hub.last_report_at = None
        connections = bridge_hub.connections
        await bridge_hub.forget()
        await until(lambda: bridge_hub.connections > connections)
        await until(lambda: len(accepted(bridge_hub)) == 2)
        await hass.async_block_till_done()
    assert len(bridge_hub.catalogs) == 1
    assert bridge_hub.instance is None
    assert not entry.runtime_data.bridge.active
    await hass.config_entries.async_unload(entry.entry_id)


async def test_no_empty_catalog_over_unknown_exported_devices(
    hass: HomeAssistant, bridge_hub: FakeBridgeHub, tv: er.RegistryEntry
) -> None:
    """The entry was added again and stored nothing: the Hub's exported devices stay (12.2)."""
    plain_ha_device(bridge_hub, TV)
    lamp = add(hass, "light.lamp", name="Lamp")
    with patch("homeassistant.helpers.instance_id.async_get", return_value="ab" * 16):
        first = await set_up(hass, bridge_hub, exported=(lamp,))
        await until(lambda: bridge_hub.answers)
        assert bridge_hub.ha_devices
        await hass.config_entries.async_remove(first.entry_id)
        await hass.async_block_till_done()
        reports = len(bridge_hub.reports)
        entry = await set_up(hass, bridge_hub, mapping={TV: tv})
        await until(lambda: issue(hass))
        await hass.async_block_till_done()
    assert len(bridge_hub.catalogs) == 1
    assert bridge_hub.ha_devices
    assert len(bridge_hub.reports) == reports
    found = issue(hass)
    assert found is not None
    assert "keeps 1 device this" in found.translation_placeholders["error"]
    await hass.config_entries.async_unload(entry.entry_id)


async def test_no_empty_catalog_when_the_export_builds_nothing(
    hass: HomeAssistant, bridge_hub: FakeBridgeHub, tv: er.RegistryEntry
) -> None:
    """An export whose entities are gone builds an empty catalog: the repair says so too."""
    plain_ha_device(bridge_hub, TV)
    lamp = add(hass, "light.lamp", name="Lamp")
    gone = add(hass, "light.gone", name="Gone")
    with patch("homeassistant.helpers.instance_id.async_get", return_value="ab" * 16):
        first = await set_up(hass, bridge_hub, exported=(lamp,))
        await until(lambda: bridge_hub.answers)
        await hass.config_entries.async_remove(first.entry_id)
        await hass.async_block_till_done()
        er.async_get(hass).async_remove("light.gone")
        entry = await set_up(hass, bridge_hub, mapping={TV: tv}, exported=(gone,))
        await until(lambda: issue(hass))
        await hass.async_block_till_done()
    assert len(bridge_hub.catalogs) == 1
    assert bridge_hub.ha_devices
    found = issue(hass)
    assert found is not None
    assert "keeps 1 device this" in found.translation_placeholders["error"]
    await hass.config_entries.async_unload(entry.entry_id)


async def test_an_empty_catalog_over_devices_out_of_the_export(
    hass: HomeAssistant, bridge_hub: FakeBridgeHub, tv: er.RegistryEntry
) -> None:
    """Devices the Hub keeps with exported: false are out of the export already (12.6)."""
    plain_ha_device(bridge_hub, TV)
    bridge_hub.not_exported = 1
    with patch("homeassistant.helpers.instance_id.async_get", return_value="ab" * 16):
        bridge_hub.instance, bridge_hub.instance_name = "ab" * 16, "Home"
        bridge_hub._refresh_snapshot()
        entry = await set_up(hass, bridge_hub, mapping={TV: tv})
        await until(lambda: accepted(bridge_hub))
    assert bridge_hub.catalogs[0]["devices"] == []
    assert issue(hass) is None
    await hass.config_entries.async_unload(entry.entry_id)


async def test_another_instance_is_the_bridge(
    hass: HomeAssistant, bridge_hub: FakeBridgeHub, tv: er.RegistryEntry
) -> None:
    """Only the bridge reports: nothing is sent, a repair says why."""
    plain_ha_device(bridge_hub, TV)
    bridge_hub.instance, bridge_hub.instance_name = OTHER, "Cottage"
    bridge_hub._refresh_snapshot()
    entry = await set_up(hass, bridge_hub, mapping={TV: tv})
    await until(lambda: issue(hass))
    found = issue(hass)
    assert found is not None
    assert "Cottage" in found.translation_placeholders["error"]
    assert bridge_hub.reports == []
    await hass.config_entries.async_unload(entry.entry_id)


async def test_reported_after_a_forget(
    hass: HomeAssistant, bridge_hub: FakeBridgeHub, tv: er.RegistryEntry
) -> None:
    """Refused while another instance is the bridge; its forget lets reports go at once."""
    plain_ha_device(bridge_hub, TV)
    bridge_hub.instance, bridge_hub.instance_name = OTHER, "Cottage"
    bridge_hub._refresh_snapshot()
    entry = await set_up(hass, bridge_hub, mapping={TV: tv})
    await until(lambda: issue(hass))
    await bridge_hub.forget()
    await until(lambda: accepted(bridge_hub))
    await answered(entry, bridge_hub, 1)
    assert issue(hass) is None
    await hass.config_entries.async_unload(entry.entry_id)


async def test_sent_again_after_a_500(
    hass: HomeAssistant, bridge_hub: FakeBridgeHub, tv: er.RegistryEntry, clock: list[float]
) -> None:
    """500, nothing applied: a repair, and the report again 5 s later (device_state.c)."""
    plain_ha_device(bridge_hub, TV)
    bridge_hub.report_fails = True
    entry = await set_up(hass, bridge_hub, mapping={TV: tv})
    await answered(entry, bridge_hub, 1)
    found = issue(hass)
    assert found is not None
    assert found.translation_placeholders["error"] == "500: out of memory"
    bridge_hub.report_fails = False
    clock[0] += 5.1
    later(hass, 5.1)
    await until(lambda: accepted(bridge_hub))
    await answered(entry, bridge_hub, 2)
    assert issue(hass) is None
    await hass.config_entries.async_unload(entry.entry_id)


async def test_answers_out_of_order_and_too_many(
    hass: HomeAssistant, bridge_hub: FakeBridgeHub, tv: er.RegistryEntry, clock: list[float]
) -> None:
    """409 seq not newer and 409 session older: sent again at once; 429: after retry_after."""
    plain_ha_device(bridge_hub, TV)

    async def next_second() -> None:
        clock[0] += 1.1
        later(hass, 1.1)
        await hass.async_block_till_done()

    with patch("custom_components.harmony_ng.report.time.time", return_value=1000.0):
        bridge_hub.report_session, bridge_hub.report_seq = 1_000_000, 41
        entry = await set_up(hass, bridge_hub, mapping={TV: tv})
        await until(lambda: accepted(bridge_hub))
    refused = bridge_hub.report_answers[0]
    assert (refused["code"], refused["last_seq"]) == (409, 41)
    await answered(entry, bridge_hub, 2)
    assert accepted(bridge_hub)[0]["seq"] == 42
    # The Hub has a newer session (the reporter's clock went back)
    bridge_hub.report_session = 2_000_000
    bridge_hub.last_report_at = None
    clock[0] += 1.1
    reporter(entry).async_connected()
    await until(lambda: len(accepted(bridge_hub)) == 2)
    assert bridge_hub.report_answers[-2]["error"] == "session older"
    await until(lambda: reporter(entry).last_answer["ok"] is True and not reporter(entry)._sending)
    report = accepted(bridge_hub)[1]
    assert (report["session"], report["seq"]) == (2_000_001, 1)
    # 429: sent again after retry_after
    bridge_hub.last_report_at = bridge_hub.clock()
    clock[0] += 1.1
    reporter(entry).async_connected()
    await until(lambda: bridge_hub.report_answers[-1].get("code") == 429)
    await until(lambda: reporter(entry).last_answer["code"] == 429 and not reporter(entry)._sending)
    bridge_hub.last_report_at = None
    await next_second()
    await until(lambda: len(accepted(bridge_hub)) == 3)
    assert issue(hass) is None
    await hass.config_entries.async_unload(entry.entry_id)


async def test_a_409_does_not_use_the_second(
    hass: HomeAssistant, bridge_hub: FakeBridgeHub, tv: er.RegistryEntry, clock: list[float]
) -> None:
    """Only accepted reports count for the Hub's 1 s: after a 409 the report goes at once."""
    plain_ha_device(bridge_hub, TV)
    bridge_hub.clock = lambda: clock[0]
    with patch("custom_components.harmony_ng.report.time.time", return_value=1000.0):
        bridge_hub.report_session, bridge_hub.report_seq = 1_000_000, 41
        entry = await set_up(hass, bridge_hub, mapping={TV: tv})
        await until(lambda: accepted(bridge_hub))
    assert [a.get("code") for a in bridge_hub.report_answers] == [409, None]
    assert accepted(bridge_hub)[0]["seq"] == 42
    await hass.config_entries.async_unload(entry.entry_id)


async def test_not_an_admin(
    hass: HomeAssistant, bridge_hub: FakeBridgeHub, tv: er.RegistryEntry
) -> None:
    """403: a repair until a report passes, or until there is nothing to report."""
    plain_ha_device(bridge_hub, TV)
    entry = await set_up(hass, bridge_hub, mapping={TV: tv}, token=USER_TOKEN)
    await until(lambda: issue(hass))
    found = issue(hass)
    assert found is not None
    assert found.translation_placeholders["error"] == "403: Forbidden: Admin access required"
    # Nothing left to report: no report can clear it any more, so it goes now
    reporter(entry).async_set_mapping({})
    await hass.async_block_till_done()
    assert issue(hass) is None
    await hass.config_entries.async_unload(entry.entry_id)


async def test_too_large_for_a_frame(
    hass: HomeAssistant, bridge_hub: FakeBridgeHub, tv: er.RegistryEntry
) -> None:
    """Not the bridge's connection: 4095 bytes, and REST above that (13.4)."""
    plain_ha_device(bridge_hub, TV)
    with patch("custom_components.harmony_ng.report.MAX_FRAME", 50):
        entry = await set_up(hass, bridge_hub, mapping={TV: tv})
        await until(lambda: accepted(bridge_hub))
    assert bridge_hub.reports[0]["via"] == "rest"
    await hass.config_entries.async_unload(entry.entry_id)


async def test_the_bridge_connection_takes_a_large_report(
    hass: HomeAssistant, bridge_hub: FakeBridgeHub
) -> None:
    """On the bridge's connection a report may be up to 65535 bytes: 96 devices fit (13.4).

    The catalog's ack may come before its ha_bridge event: the event is queued first, but
    an ack ready between the main loop's two sends goes out first (ha_bridge.c,
    hub_daemon.c). The ack alone makes the connection the bridge.
    """
    lamp = add(hass, "light.lamp", name="Lamp")
    bridge_hub.status_gate = asyncio.Event()
    with patch("custom_components.harmony_ng.report.MAX_FRAME", 50):
        entry = await set_up(hass, bridge_hub, exported=(lamp,))
        await until(lambda: bridge_hub.reports)
    assert entry.runtime_data.coordinator.data.ha_bridge.instance is None
    bridge_hub.status_gate.set()
    await until(lambda: accepted(bridge_hub))
    assert bridge_hub.reports[0]["via"] == "ws"
    await hass.config_entries.async_unload(entry.entry_id)


async def test_reported_again_after_a_reconnect(
    hass: HomeAssistant, bridge_hub: FakeBridgeHub, tv: er.RegistryEntry
) -> None:
    """After a reconnect (also a Hub restart), at once: the Hub keeps no state (rule 5)."""
    plain_ha_device(bridge_hub, TV)
    entry = await set_up(hass, bridge_hub, mapping={TV: tv})
    await until(lambda: accepted(bridge_hub))
    bridge_hub.last_report_at = None
    reporter(entry)._last_sent = None
    await bridge_hub.drop_clients()
    await until(lambda: len(accepted(bridge_hub)) == 2)
    assert accepted(bridge_hub)[1]["seq"] == 2
    await hass.config_entries.async_unload(entry.entry_id)


# Answers a real Hub does not give easily: the fake transport


@pytest.fixture
def reports_transport(fake_transport: FakeTransport) -> FakeTransport:
    hub = fake_transport.snapshot.hub
    fake_transport.snapshot = replace(
        fake_transport.snapshot,
        hub=replace(hub, capabilities=hub.capabilities | {"device_state_reports"}),
    )
    fake_transport.inventory = replace(
        fake_transport.inventory,
        devices=tuple(
            replace(d, state_source="ha") if d.id == TV else d
            for d in fake_transport.inventory.devices
        ),
    )
    return fake_transport


async def set_up_fake(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, mapping: dict[str, str]
) -> MockConfigEntry:
    mock_config_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        mock_config_entry, options={CONF_STATE_ENTITIES: mapping}
    )
    assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    return mock_config_entry


async def test_refusals_and_rejected_entries(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    reports_transport: FakeTransport,
    tv: er.RegistryEntry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """400 raises the repair; a rejected entry is logged and kept for diagnostics."""
    reports_transport.bridge_replies = [
        {"type": "ack", "ok": False, "code": 400, "error": "states: a device named twice"},
        {"type": "ack", "ok": True, "accepted": 0,
         "rejected": [{"device": TV, "error": "state source is probe"}]},
        HarmonyNgConnectionError("down"),
    ]  # fmt: skip
    entry = await set_up_fake(hass, mock_config_entry, {TV: tv.id})
    await until(lambda: issue(hass))
    found = issue(hass)
    assert found is not None
    assert found.translation_placeholders["error"] == "400: states: a device named twice"
    reporter(entry)._last_sent = None
    reporter(entry).async_connected()
    await until(lambda: reporter(entry).rejected)
    assert "state source is probe" in caplog.text
    assert issue(hass) is None
    data = await async_get_config_entry_diagnostics(hass, entry)
    assert data["reports"]["rejected"] == [{"device": TV, "error": "state source is probe"}]
    assert data["reports"]["devices"] == [TV]
    # No answer: the next connect reports again
    reporter(entry)._last_sent = None
    reporter(entry).async_connected()
    await until(lambda: len(reports_transport.bridge_requests) == 3)
    await hass.config_entries.async_unload(entry.entry_id)


async def test_a_mapped_device_that_lost_its_source(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    reports_transport: FakeTransport,
    tv: er.RegistryEntry,
) -> None:
    """Only devices whose stateSource is ha are reported; a mapping to a gone entity neither."""
    entry = await set_up_fake(hass, mock_config_entry, {SOUNDBAR: tv.id, TV: "0" * 32})
    later(hass, 5)
    await hass.async_block_till_done()
    assert reports_transport.bridge_requests == []
    assert reporter(entry).sources() == {}
    await hass.config_entries.async_unload(entry.entry_id)


# The options step


async def open_state(hass: HomeAssistant, entry: MockConfigEntry) -> dict[str, Any]:
    result = await hass.config_entries.options.async_init(entry.entry_id)
    return await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "state"}
    )


async def test_state_step_needs_firmware_and_a_device(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, fake_transport: FakeTransport
) -> None:
    mock_config_entry.add_to_hass(hass)
    assert (await open_state(hass, mock_config_entry))["reason"] == "not_loaded"
    assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    assert (await open_state(hass, mock_config_entry))["reason"] == "state_firmware_too_old"
    await hass.config_entries.async_unload(mock_config_entry.entry_id)


async def test_state_step_without_a_ha_device(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, reports_transport: FakeTransport
) -> None:
    """The step says how to set a device's state source when none has it."""
    reports_transport.inventory = replace(
        reports_transport.inventory,
        devices=tuple(replace(d, state_source=None) for d in reports_transport.inventory.devices),
    )
    entry = await set_up_fake(hass, mock_config_entry, {})
    assert (await open_state(hass, entry))["reason"] == "state_no_device"
    await hass.config_entries.async_unload(entry.entry_id)


async def test_state_step_maps_and_reports(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    reports_transport: FakeTransport,
    tv: er.RegistryEntry,
) -> None:
    """Only devices with the source ha; own and unregistered entities refused; no reload."""
    entry = await set_up_fake(hass, mock_config_entry, {})
    runtime = entry.runtime_data
    result = await open_state(hass, entry)
    assert result["step_id"] == "state"
    schema = result["data_schema"]
    assert schema is not None
    assert [str(key) for key in schema.schema] == ["LG OLED TV"]
    (selector,) = schema.schema.values()
    assert {"climate", "media_player"} <= set(selector.config["domain"])
    hass.states.async_set("media_player.yaml_only", "on")
    own = next(
        e.entity_id
        for e in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
        if e.domain == "remote"
    )
    for entity_id, problem in (
        ("media_player.yaml_only", "has no unique id"),
        (own, "belongs to this integration"),
    ):
        refused = await hass.config_entries.options.async_configure(
            result["flow_id"], {"LG OLED TV": entity_id}
        )
        assert refused["errors"] == {"base": "state_refused"}
        assert problem in refused["description_placeholders"]["problems"]
    done = await hass.config_entries.options.async_configure(
        result["flow_id"], {"LG OLED TV": tv.entity_id}
    )
    assert done["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_STATE_ENTITIES] == {TV: tv.id}
    await until(lambda: reports_transport.bridge_requests)
    action, report = reports_transport.bridge_requests[0]
    assert action == "device_state"
    assert report["states"][0]["device"] == TV
    assert entry.runtime_data is runtime
    # The form shows the current mapping; an empty field stops reporting the device
    result = await open_state(hass, entry)
    (key,) = result["data_schema"].schema
    assert key.description == {"suggested_value": tv.entity_id}
    await hass.config_entries.options.async_configure(result["flow_id"], {})
    assert entry.options[CONF_STATE_ENTITIES] == {}
    assert reporter(entry).sources() == {}
    await hass.config_entries.async_unload(entry.entry_id)


async def test_state_step_with_two_devices_of_one_name(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    reports_transport: FakeTransport,
    tv: er.RegistryEntry,
) -> None:
    """The Hub keeps no device name unique: a shared name takes the ids, each its own field."""
    reports_transport.inventory = replace(
        reports_transport.inventory,
        devices=tuple(
            replace(d, state_source="ha", name="LG OLED TV") if d.id == SOUNDBAR else d
            for d in reports_transport.inventory.devices
        ),
    )
    bar = add(hass, "switch.soundbar", name="Soundbar")
    entry = await set_up_fake(hass, mock_config_entry, {})
    result = await open_state(hass, entry)
    first, second = f"LG OLED TV ({TV})", f"LG OLED TV ({SOUNDBAR})"
    assert [str(key) for key in result["data_schema"].schema] == [first, second]
    done = await hass.config_entries.options.async_configure(
        result["flow_id"], {first: tv.entity_id, second: bar.entity_id}
    )
    assert done["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_STATE_ENTITIES] == {TV: tv.id, SOUNDBAR: bar.id}
    await hass.config_entries.async_unload(entry.entry_id)


async def test_an_unanswered_report_is_sent_again(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    reports_transport: FakeTransport,
    tv: er.RegistryEntry,
    clock: list[float],
) -> None:
    """No answer while the socket stays up: sent again 5 s later, so the 90 s rule never runs out."""
    reports_transport.bridge_replies = [HarmonyNgConnectionError("device_state: no reply")]
    entry = await set_up_fake(hass, mock_config_entry, {TV: tv.id})
    await until(lambda: reports_transport.bridge_requests and not reporter(entry)._sending)
    clock[0] += 5.1
    later(hass, 5.1)
    await until(lambda: len(reports_transport.bridge_requests) == 2)
    await hass.config_entries.async_unload(entry.entry_id)


async def test_only_what_the_hub_sees_is_sent(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    reports_transport: FakeTransport,
    tv: er.RegistryEntry,
    clock: list[float],
) -> None:
    """A change the report does not carry (a media position) sends nothing; one it does, sends."""
    entry = await set_up_fake(hass, mock_config_entry, {TV: tv.id})
    await until(lambda: reporter(entry).last_answer is not None and not reporter(entry)._sending)
    attributes = dict(hass.states.get("media_player.tv").attributes)
    hass.states.async_set("media_player.tv", "playing", {**attributes, "media_position": 42})
    await hass.async_block_till_done()
    assert reporter(entry)._due == clock[0] + 30
    hass.states.async_set("media_player.tv", "paused", attributes)
    await hass.async_block_till_done()
    assert reporter(entry)._due == clock[0] + 2
    await hass.config_entries.async_unload(entry.entry_id)


async def test_what_a_key_changed_goes_sooner(
    hass: HomeAssistant, bridge_hub: FakeBridgeHub, clock: list[float]
) -> None:
    """The first change after a command of the Hub is reported at once, the others as usual."""
    lamp = add(hass, "light.lamp", capabilities={"supported_color_modes": ["brightness"]})
    hass.states.async_set("light.lamp", "on", {"brightness": 128})

    def show(brightness: int) -> None:
        hass.states.async_set("light.lamp", "on", {"brightness": brightness})

    during: list[int] = []

    async def turn_on(_call: ServiceCall) -> None:
        # Most entities show the new value before their call returns
        for brightness in during:
            show(brightness)
        clock[0] += 5

    hass.services.async_register("light", "turn_on", turn_on)
    entry = await set_up(hass, bridge_hub, exported=(lamp,))
    entry.runtime_data.bridge._clock = lambda: clock[0]
    await answered(entry, bridge_hub, 1)

    async def due_after(*changes: int, press: bool = True, wait: float = 0) -> float:
        """Return in how many seconds a report is due after a key and the lamp's changes."""
        # As after a report: nothing due but the heartbeat
        reporter(entry)._cancel_timer()
        if press:
            assert (await bridge_hub.command(lamp.id, "brightness", by=10))["ok"] is True
        if reporter(entry)._due is not None:
            return round(reporter(entry)._due - (clock[0] - 5), 1)
        clock[0] += wait
        for brightness in changes:
            show(brightness)
        await hass.async_block_till_done()
        assert reporter(entry)._due is not None
        return round(reporter(entry)._due - clock[0], 1)

    # During the call, which uses the command up: what comes after it is no answer to the key
    during[:] = [140]
    assert await due_after() == 0.2
    during.clear()
    assert await due_after(150, press=False) == 2
    # After the call, once
    assert await due_after(160) == 0.2
    assert await due_after(170, press=False) == 2
    # Too late to be the key's
    assert await due_after(180, wait=2.9) == 0.2
    assert await due_after(190, wait=3) == 2
    # And the Hub gets it
    reporter(entry)._cancel_timer()
    clock[0] += 2
    bridge_hub.last_report_at = None
    assert (await bridge_hub.command(lamp.id, "brightness", by=10))["ok"] is True
    show(255)
    await hass.async_block_till_done()
    later(hass, 0.3)
    await until(lambda: len(accepted(bridge_hub)) == 2)
    assert accepted(bridge_hub)[-1]["states"][0]["level"] == 1
    await hass.config_entries.async_unload(entry.entry_id)


async def test_the_room_is_not_what_a_key_changed(
    hass: HomeAssistant, bridge_hub: FakeBridgeHub, clock: list[float]
) -> None:
    """A thermostat that tells the room's temperature first still reports its target soon."""
    heater = add(hass, "climate.a", features=AC, capabilities=climate_offer(), state="heat")

    async def show(target: float, room: float) -> float:
        """Return in how many seconds a report is due after a change."""
        attributes = {"temperature": target, "current_temperature": room, "fan_mode": "low"}
        hass.states.async_set("climate.a", "heat", attributes)
        await hass.async_block_till_done()
        due = reporter(entry)._due
        assert due is not None
        return round(due - clock[0], 1)

    async def set_temperature(_call: ServiceCall) -> None:
        pass

    async def press() -> None:
        assert (await bridge_hub.command(heater.id, "temperature", value=0.5))["ok"] is True

    hass.services.async_register("climate", "set_temperature", set_temperature)
    entry = await set_up(hass, bridge_hub, exported=(heater,))
    entry.runtime_data.bridge._clock = lambda: clock[0]
    await answered(entry, bridge_hub, 1)
    # The first report after a start has no degrees yet
    await show(21, 19)
    later(hass, 2.1)
    clock[0] += 2.1
    await until(lambda: len(accepted(bridge_hub)) == 2)
    await hass.async_block_till_done()

    reporter(entry)._cancel_timer()
    await press()
    assert await show(21, 19.5) == 2
    clock[0] += 0.5
    assert await show(23, 19.5) == 0.2
    # Both at once are the key's too
    reporter(entry)._cancel_timer()
    await press()
    assert await show(24, 20) == 0.2
    await hass.config_entries.async_unload(entry.entry_id)


async def test_a_power_command_waits_for_its_state_to_settle(
    hass: HomeAssistant, bridge_hub: FakeBridgeHub, clock: list[float]
) -> None:
    """A player that says off, its old on again, then off must not tell the Hub all three."""
    player = add(
        hass, "media_player.tv", features=MediaPlayerEntityFeature.TURN_OFF, state="playing"
    )

    async def turn_off(_call: ServiceCall) -> None:
        hass.states.async_set("media_player.tv", "off")

    hass.services.async_register("media_player", "turn_off", turn_off)
    entry = await set_up(hass, bridge_hub, exported=(player,))
    entry.runtime_data.bridge._clock = lambda: clock[0]
    await answered(entry, bridge_hub, 1)
    reporter(entry)._cancel_timer()
    assert (await bridge_hub.command(player.id, "off"))["ok"] is True
    await hass.async_block_till_done()
    assert reporter(entry)._due == clock[0] + 2
    await hass.config_entries.async_unload(entry.entry_id)


async def test_the_bridge_is_asked_once_per_connection(
    hass: HomeAssistant, bridge_hub: FakeBridgeHub, tv: er.RegistryEntry, clock: list[float]
) -> None:
    """A refused catalog is not sent again on every change; the next connect asks again."""
    plain_ha_device(bridge_hub, TV)
    with patch("homeassistant.helpers.instance_id.async_get", return_value="ab" * 16):
        bridge_hub.instance, bridge_hub.instance_name = "ab" * 16, "Home"
        bridge_hub._refresh_snapshot()
        # 413: a refusal the bridge does not retry by itself
        bridge_hub.store_too_large = True
        entry = await set_up(hass, bridge_hub, mapping={TV: tv})
        await until(lambda: bridge_hub.answers)
        for value in ("off", "on", "off"):
            hass.states.async_set("media_player.tv", value)
            clock[0] += 3
            later(hass, 2.1)
            await hass.async_block_till_done()
        assert len(bridge_hub.catalogs) == 1
        assert bridge_hub.reports == []
        bridge_hub.store_too_large = False
        clock[0] += 3
        await bridge_hub.drop_clients()
        await until(lambda: accepted(bridge_hub))
    assert len(bridge_hub.catalogs) == 2
    await hass.config_entries.async_unload(entry.entry_id)


async def test_a_report_due_while_one_is_on_its_way(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    reports_transport: FakeTransport,
    tv: er.RegistryEntry,
    clock: list[float],
) -> None:
    """It goes after the answer, not lost; a change of one of two entities reports both."""
    reports_transport.inventory = replace(
        reports_transport.inventory,
        devices=tuple(
            replace(d, state_source="ha") if d.id == SOUNDBAR else d
            for d in reports_transport.inventory.devices
        ),
    )
    bar = add(hass, "switch.soundbar", name="Soundbar")
    release = asyncio.Event()
    answer = {"type": "ack", "ok": True, "accepted": 2, "rejected": []}

    async def slow(action: str, fields: Any, **_: Any) -> dict[str, Any]:
        reports_transport.bridge_requests.append((action, fields))
        await release.wait()
        return answer

    with patch.object(reports_transport, "bridge_request", slow):
        entry = await set_up_fake(hass, mock_config_entry, {TV: tv.id, SOUNDBAR: bar.id})
        await until(lambda: reports_transport.bridge_requests)
        assert reporter(entry)._sending
        hass.states.async_set("switch.soundbar", "off")
        clock[0] += 2.1
        later(hass, 2.1)
        await hass.async_block_till_done()
        assert reporter(entry)._again
        release.set()
        await until(lambda: not reporter(entry)._sending and reporter(entry)._due is not None)
        clock[0] += 1.1
        later(hass, 1.1)
        await until(lambda: len(reports_transport.bridge_requests) == 2)
    states = reports_transport.bridge_requests[1][1]["states"]
    assert [s["device"] for s in states] == [TV, SOUNDBAR]
    await hass.config_entries.async_unload(entry.entry_id)


async def test_nothing_after_unload(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    reports_transport: FakeTransport,
    tv: er.RegistryEntry,
    clock: list[float],
) -> None:
    """A report on its way at unload, with another due after it: no timer, no task after it."""
    release = asyncio.Event()

    async def slow(action: str, fields: Any, **_: Any) -> dict[str, Any]:
        reports_transport.bridge_requests.append((action, fields))
        await release.wait()
        return {"type": "ack", "ok": True, "accepted": 1, "rejected": []}

    with patch.object(reports_transport, "bridge_request", slow):
        entry = await set_up_fake(hass, mock_config_entry, {TV: tv.id})
        await until(lambda: reports_transport.bridge_requests)
        hass.states.async_set("media_player.tv", "off")
        clock[0] += 2.1
        later(hass, 2.1)
        await hass.async_block_till_done()
        the_reporter = reporter(entry)
        assert the_reporter._again
        sends: list[None] = []

        async def counted() -> None:
            sends.append(None)

        with patch.object(the_reporter, "_send", counted):
            await hass.config_entries.async_unload(entry.entry_id)
            clock[0] += 31
            later(hass, 31)
            await hass.async_block_till_done()
    assert sends == []
    assert len(reports_transport.bridge_requests) == 1
    assert the_reporter._unsub_timer is None


async def test_the_heartbeat_counts_from_the_send(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    reports_transport: FakeTransport,
    tv: er.RegistryEntry,
    clock: list[float],
) -> None:
    """Rule 3, at least every 30 s: the time the answer took is not added."""
    release = asyncio.Event()

    async def slow(action: str, fields: Any, **_: Any) -> dict[str, Any]:
        reports_transport.bridge_requests.append((action, fields))
        await release.wait()
        return {"type": "ack", "ok": True, "accepted": 1, "rejected": []}

    with patch.object(reports_transport, "bridge_request", slow):
        entry = await set_up_fake(hass, mock_config_entry, {TV: tv.id})
        await until(lambda: reports_transport.bridge_requests)
        sent = clock[0]
        clock[0] += 3
        release.set()
        await until(lambda: reporter(entry).last_answer is not None)
    assert reporter(entry)._due == sent + 30
    await hass.config_entries.async_unload(entry.entry_id)


async def test_a_renamed_entity_is_followed(
    hass: HomeAssistant, bridge_hub: FakeBridgeHub, tv: er.RegistryEntry, clock: list[float]
) -> None:
    """A new entity id, mapped or exported, is followed at once, not at the next heartbeat."""
    plain_ha_device(bridge_hub, TV)
    lamp = add(hass, "light.lamp", name="Lamp")
    hass.states.async_set("light.lamp", "on")
    entry = await set_up(hass, bridge_hub, mapping={TV: tv}, exported=(lamp,))
    await until(lambda: accepted(bridge_hub))
    registry = er.async_get(hass)
    registry.async_update_entity("media_player.tv", new_entity_id="media_player.living_tv")
    await hass.async_block_till_done()
    assert "media_player.living_tv" in reporter(entry)._entity_ids
    registry.async_update_entity("light.lamp", new_entity_id="light.desk")
    await hass.async_block_till_done()
    # The bridge rebuilds its catalog after the registry settles (bridge.CHANGE_DELAY)
    clock[0] += 1.1
    later(hass, 1.1)
    await hass.async_block_till_done()
    assert "light.desk" in reporter(entry)._entity_ids
    assert len(bridge_hub.catalogs) == 1
    await hass.config_entries.async_unload(entry.entry_id)


async def test_a_last_report_when_the_last_device_goes(
    hass: HomeAssistant, bridge_hub: FakeBridgeHub, tv: er.RegistryEntry, clock: list[float]
) -> None:
    """Rule 1: one report with no device makes the Hub's devices unknown at once; then nothing."""
    plain_ha_device(bridge_hub, TV)
    entry = await set_up(hass, bridge_hub, mapping={TV: tv})
    await answered(entry, bridge_hub, 1)
    assert bridge_hub.device_states[TV]["power"] == "on"
    clock[0] += 1.1
    bridge_hub.last_report_at = None
    reporter(entry).async_set_mapping({})
    await until(lambda: len(accepted(bridge_hub)) == 2)
    await answered(entry, bridge_hub, 2)
    assert accepted(bridge_hub)[1]["states"] == []
    assert (bridge_hub.device_states[TV]["available"], bridge_hub.device_states[TV]["power"]) == (
        False,
        "unknown",
    )
    clock[0] += 31
    later(hass, 31)
    await hass.async_block_till_done()
    assert len(bridge_hub.reports) == 2
    assert reporter(entry)._unsub_timer is None
    await hass.config_entries.async_unload(entry.entry_id)


async def test_a_refused_last_report_is_not_repaired(
    hass: HomeAssistant, bridge_hub: FakeBridgeHub, tv: er.RegistryEntry, clock: list[float]
) -> None:
    """A last report refused, here 500: no repair, not sent again; the 90 s rule does it."""
    plain_ha_device(bridge_hub, TV)
    entry = await set_up(hass, bridge_hub, mapping={TV: tv})
    await answered(entry, bridge_hub, 1)
    clock[0] += 1.1
    bridge_hub.last_report_at = None
    bridge_hub.report_fails = True
    reporter(entry).async_set_mapping({})
    await answered(entry, bridge_hub, 2)
    clock[0] += 6
    later(hass, 6)
    await hass.async_block_till_done()
    assert len(bridge_hub.reports) == 2
    assert issue(hass) is None
    assert reporter(entry)._unsub_timer is None
    await hass.config_entries.async_unload(entry.entry_id)


async def test_no_last_report_off_the_bridge(
    hass: HomeAssistant, bridge_hub: FakeBridgeHub, tv: er.RegistryEntry, clock: list[float]
) -> None:
    """With our instance stored only the bridge may send it; none is claimed for it."""
    plain_ha_device(bridge_hub, TV)
    with patch("homeassistant.helpers.instance_id.async_get", return_value="ab" * 16):
        bridge_hub.instance, bridge_hub.instance_name = "ab" * 16, "Home"
        bridge_hub._refresh_snapshot()
        entry = await set_up(hass, bridge_hub, mapping={TV: tv})
        await until(lambda: accepted(bridge_hub))
        await answered(entry, bridge_hub, 1)
        # As after a reconnect, before the catalog's ack
        entry.runtime_data.bridge._acked_here = False
        clock[0] += 1.1
        reporter(entry).async_set_mapping({})
        later(hass, 0.1)
        await hass.async_block_till_done()
    assert len(bridge_hub.reports) == 1
    assert len(bridge_hub.catalogs) == 1
    assert not reporter(entry)._farewell
    await hass.config_entries.async_unload(entry.entry_id)


async def test_an_unanswered_last_report_is_not_sent_again(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    reports_transport: FakeTransport,
    tv: er.RegistryEntry,
    clock: list[float],
) -> None:
    """No answer to the last report: it is not sent again."""
    entry = await set_up_fake(hass, mock_config_entry, {TV: tv.id})
    await until(lambda: reporter(entry)._hub_knows)
    calls: list[str] = []

    async def unanswered(action: str, fields: Any, **_: Any) -> dict[str, Any]:
        calls.append(action)
        raise HarmonyNgConnectionError("no answer")

    with patch.object(reports_transport, "bridge_request", unanswered):
        clock[0] += 1.1
        reporter(entry).async_set_mapping({})
        await until(lambda: calls)
        clock[0] += 6
        later(hass, 6)
        await hass.async_block_till_done()
    assert calls == ["device_state"]
    assert not reporter(entry)._farewell
    await hass.config_entries.async_unload(entry.entry_id)
