"""The catalog builder of the Home Assistant bridge (Harmony-NG docs/API.md section 12.2)."""

from __future__ import annotations

from typing import Any

import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.harmony_ng.const import DOMAIN
from custom_components.harmony_ng.export import (
    MAX_FRAME,
    Climate,
    CommandError,
    Profile,
    _options,
    build_catalog,
    clean_text,
    degrees_range,
    grouped_key,
    kelvin_range,
    reliable,
)
from custom_components.harmony_ng.pyharmonyng import Device
from homeassistant.components.climate import ClimateEntityFeature
from homeassistant.components.cover import CoverEntityFeature
from homeassistant.components.fan import FanEntityFeature
from homeassistant.components.media_player import MediaPlayerEntityFeature
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import area_registry as ar, device_registry as dr, entity_registry as er
from homeassistant.util.unit_system import US_CUSTOMARY_SYSTEM

from .pyharmonyng.conftest import load_json

INSTANCE = "8a0c5bd3e2c14b8f9d7e6a5b4c3d2e1f"
CF = ClimateEntityFeature
MP = MediaPlayerEntityFeature
TV_FEATURES = (
    MP.TURN_ON
    | MP.TURN_OFF
    | MP.VOLUME_STEP
    | MP.VOLUME_SET
    | MP.VOLUME_MUTE
    | MP.PLAY
    | MP.PAUSE
    | MP.STOP
    | MP.NEXT_TRACK
    | MP.PREVIOUS_TRACK
    | MP.SELECT_SOURCE
)


def add(
    hass: HomeAssistant,
    entity_id: str,
    *,
    name: str | None = None,
    area_id: str | None = None,
    features: int = 0,
    capabilities: dict[str, Any] | None = None,
    platform: str = "demo",
    state: str | None = "on",
) -> er.RegistryEntry:
    """Register an entity as an integration would, and give it a state."""
    domain, object_id = entity_id.split(".")
    entry = er.async_get(hass).async_get_or_create(
        domain,
        platform,
        object_id,
        suggested_object_id=object_id,
        original_name=name or object_id.replace("_", " ").title(),
        supported_features=features,
        capabilities=capabilities,
    )
    if area_id is not None:
        entry = er.async_get(hass).async_update_entity(entry.entity_id, area_id=area_id)
    if state is not None:
        hass.states.async_set(entry.entity_id, state)
    return entry


def build(hass: HomeAssistant, *entries: er.RegistryEntry, **kwargs: Any):
    return build_catalog(
        hass,
        instance=INSTANCE,
        export=[entry.id for entry in entries],
        names=kwargs.get("names", {}),
        profiles=kwargs.get("profiles", {}),
        light_color=kwargs.get("light_color", False),
        climate=kwargs.get("climate", True),
        value_by=kwargs.get("value_by", False),
        hub_devices=kwargs.get("hub_devices", ()),
    )


async def test_a_light_as_the_section_shows_it(hass: HomeAssistant) -> None:
    """12.2 example: a dimmable light, its keys, names, kinds, class and stateField."""
    area = ar.async_get(hass).async_create("Living room")
    light = add(
        hass,
        "light.living",
        name="Living lights",
        area_id=area.id,
        capabilities={"supported_color_modes": ["brightness"]},
    )
    catalog = build(hass, light)
    assert catalog.instance == INSTANCE
    assert catalog.name == hass.config.location_name
    (device,) = catalog.to_json()["devices"]
    example = load_json("bridge/catalog")["devices"][0]
    assert {k: device[k] for k in ("name", "group", "area")} == {
        k: example[k] for k in ("name", "group", "area")
    }
    assert device["key"] == light.id
    # State reports come with step 3: no device says it will report yet
    assert device["state"] is False
    sent = {command["key"]: command for command in device["commands"]}
    for command in example["commands"]:
        mine = sent[command["key"]]
        assert {k: mine[k] for k in command if k != "label"} == {
            k: v for k, v in command.items() if k != "label"
        }
    assert list(sent) == ["toggle", "on", "off", "bright_up", "bright_down", "brightness"]
    # Every command names its class, so the Hub never guesses it from the name
    assert {command["class"] for command in device["commands"]} >= {"power_toggle", "step"}


def light_modes(*modes: str, ends: tuple[Any, Any] = (2202, 6535)) -> dict[str, Any]:
    """Return a light's capabilities as the registry keeps them."""
    capabilities: dict[str, Any] = {"supported_color_modes": list(modes)}
    if "color_temp" in modes:
        capabilities["min_color_temp_kelvin"], capabilities["max_color_temp_kelvin"] = ends
    return capabilities


@pytest.mark.parametrize(
    ("modes", "keys"),
    [
        (("onoff",), []),
        (("brightness",), []),
        (("white",), []),
        (("color_temp",), ["color_temp"]),
        (("hs",), ["color_temp", "hue"]),
        (("xy",), ["color_temp", "hue"]),
        (("rgb",), ["color_temp", "hue"]),
        (("rgbw",), ["color_temp", "hue"]),
        (("rgbww",), ["color_temp", "hue"]),
        (("color_temp", "xy"), ["color_temp", "hue"]),
    ],
)
async def test_a_lights_white_and_colour(
    hass: HomeAssistant, modes: tuple[str, ...], keys: list[str]
) -> None:
    """12.2: White and Color for the modes that have them, only on a Hub that takes them."""
    light = add(hass, "light.desk", capabilities=light_modes(*modes))
    (new,) = build(hass, light, light_color=True).devices
    (old,) = build(hass, light).devices
    assert [c.key for c in new.commands if c.key in ("color_temp", "hue")] == keys
    assert [c for c in new.commands if c.key not in ("color_temp", "hue")] == list(old.commands)
    sent = {c["key"]: c for c in new.to_json()["commands"]}
    if "color_temp" in keys:
        assert sent["color_temp"] == {
            "key": "color_temp",
            "name": "ColorTemperature",
            "label": "White",
            "kind": "slider",
            "class": "action",
            "stateField": "color_temp",
            # Its own range; a white mixed from the colours has the integration's
            "range": [2202, 6535] if "color_temp" in modes else [2000, 6500],
        }
    if "hue" in keys:
        assert sent["hue"] == {
            "key": "hue",
            "name": "Hue",
            "label": "Color",
            "kind": "slider",
            "class": "action",
            "stateField": "hue",
        }


async def test_white_and_colour_service_data(hass: HomeAssistant) -> None:
    """12.2: linear in kelvin from the warmest; 0 to 360 degrees at full saturation."""
    light = add(hass, "light.desk", capabilities=light_modes("color_temp", "hs", ends=(2000, 6500)))
    (device,) = build(hass, light, light_color=True).devices
    white, hue = device.command("color_temp"), device.command("hue")
    assert white is not None and hue is not None
    for value, kelvin in ((0, 2000), (0.155, 2698), (0.5, 4250), (1, 6500)):
        assert white.service_data(value, None) == {
            "entity_id": "light.desk",
            "color_temp_kelvin": kelvin,
        }
    for value, degrees in ((0, 0), (0.333, 119.9), (0.76, 273.6), (1, 360)):
        assert hue.service_data(value, None) == {
            "entity_id": "light.desk",
            "hs_color": [degrees, 100],
        }
    for command in (white, hue):
        for bad in (1.01, -0.1, True, "0.5", None):
            with pytest.raises(CommandError, match="value out of range"):
                command.service_data(bad, None)


async def test_a_lights_profile(hass: HomeAssistant) -> None:
    """Kept while the light is not there; one stored before white and colour offers neither."""
    light = add(hass, "light.desk", capabilities=light_modes("color_temp", "xy"))
    first = build(hass, light, light_color=True)
    stored = first.profiles[light.id]
    assert stored == Profile(brightness=True, white=(2202, 6535), color=True)
    assert Profile.from_json(stored.to_json()) == stored
    entry = er.async_get(hass).async_update_entity(light.entity_id, capabilities=None)
    hass.states.async_set(light.entity_id, "unavailable")
    again = build(hass, entry, light_color=True, profiles={light.id: stored})
    assert again.to_json() == first.to_json()
    before = Profile.from_json({"features": 0, "brightness": True, "sources": []})
    assert before == Profile(brightness=True)
    (device,) = build(hass, entry, light_color=True, profiles={light.id: before}).devices
    assert [c.key for c in device.commands][-1] == "brightness"


async def test_a_mixed_whites_profile(hass: HomeAssistant) -> None:
    """A light with only colours, stored before it had a white, gets it when it is there."""
    light = add(hass, "light.strip", capabilities=light_modes("rgb"))
    before = Profile.from_json({"brightness": True, "white": None, "color": True})
    catalog = build(hass, light, light_color=True, profiles={light.id: before})
    stored = catalog.profiles[light.id]
    assert stored == Profile(brightness=True, white=(2000, 6500), color=True)
    assert Profile.from_json(stored.to_json()) == stored
    white = catalog.devices[0].command("color_temp")
    assert white is not None
    assert white.service_data(0.156, None)["color_temp_kelvin"] == 2702


async def test_a_white_without_a_range(hass: HomeAssistant) -> None:
    """No range the Hub takes: no White, since its value could not be told in kelvin."""
    light = add(hass, "light.desk", capabilities=light_modes("color_temp", "xy", ends=(None, None)))
    (device,) = build(hass, light, light_color=True).devices
    assert device.command("color_temp") is None
    assert device.command("hue") is not None


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ((2000, 6535), (2000, 6535)),
        ([2202.4, 6535.6], (2202, 6536)),
        ((1, 65535), (1, 65535)),
        ((6535, 2000), None),
        ((3000, 3000), None),
        ((3000.1, 3000.4), None),
        ((0, 6535), None),
        ((2000, 65536), None),
        ((2000, None), None),
        ((True, 6535), None),
        (("2000", "6535"), None),
        ((2000,), None),
        ((float("nan"), 6535), None),
        (None, None),
    ],
)
def test_kelvin_range(value: Any, expected: tuple[int, int] | None) -> None:
    """12.2 `range`: two whole numbers from 1 to 65535, the lower one first."""
    assert kelvin_range(value) == expected


AC = CF.TARGET_TEMPERATURE | CF.FAN_MODE | CF.TURN_ON | CF.TURN_OFF


def climate_offer(**kwargs: Any) -> dict[str, Any]:
    """Return an air conditioner's capabilities as the registry keeps them."""
    return {
        "hvac_modes": ["off", "heat_cool", "cool", "heat", "fan_only", "dry"],
        "min_temp": 17,
        "max_temp": 30,
        "target_temp_step": 1.0,
        "fan_modes": ["auto", "low", "Turbo"],
        **kwargs,
    }


async def test_an_air_conditioner(hass: HomeAssistant) -> None:
    """12.2: the target with its range, step and unit, the modes and the fan's speeds."""
    entity = add(hass, "climate.ac", features=AC, capabilities=climate_offer(), state="cool")
    (device,) = build(hass, entity).devices
    assert device.group == "climate"
    sent = device.to_json()["commands"]
    assert sent[:3] == [
        {
            "key": "temperature",
            "name": "Temperature",
            "label": "Temperature",
            "kind": "slider",
            "class": "action",
            "stateField": "level",
            "range": [17, 30],
            "step": 1,
            "unit": "°C",
        },
        {
            "key": "mode",
            "name": "Mode",
            "label": "Mode",
            "kind": "select",
            "class": "action",
            "stateField": "mode",
            # In an order of the integration's: each entity lists its modes in its own
            "options": ["Off", "Heat", "Cool", "Heat/Cool", "Dry", "Fan only"],
        },
        {
            "key": "fan_mode",
            "name": "FanMode",
            "label": "Fan",
            "kind": "select",
            "class": "action",
            "stateField": "fan_mode",
            "options": ["auto", "low", "Turbo"],
        },
    ]
    assert [command["key"] for command in sent[3:]] == ["toggle", "on", "off"]


async def test_a_hub_that_takes_no_climate(hass: HomeAssistant) -> None:
    """One field it does not know and it refuses the whole catalog: the entity is left out."""
    light = add(hass, "light.desk")
    entity = add(hass, "climate.ac", features=AC, capabilities=climate_offer())
    catalog = build(hass, entity, light, climate=False)
    assert [device.key for device in catalog.devices] == [light.id]
    assert [(o.entity, o.reason) for o in catalog.left_out] == [
        ("climate.ac", "needs newer firmware on the Hub")
    ]


@pytest.mark.parametrize(
    ("features", "offer", "keys"),
    [
        # A fridge: always in the same mode, no on and off
        (CF.TARGET_TEMPERATURE, {"hvac_modes": ["auto"]}, ["temperature"]),
        # A thermostat with a low and a high target only
        (CF.TARGET_TEMPERATURE_RANGE, {}, ["mode"]),
        # A range the Hub would refuse
        (CF.TARGET_TEMPERATURE, {"min_temp": 30}, ["mode"]),
        (CF.TARGET_TEMPERATURE, {"max_temp": None}, ["mode"]),
        # Nothing to choose from
        (CF.FAN_MODE, {"fan_modes": None}, ["mode"]),
        (CF.FAN_MODE, {"fan_modes": ["auto"]}, ["mode"]),
        (CF.FAN_MODE, {"fan_modes": ["auto", "on"], "hvac_modes": None}, ["fan_mode"]),
        (CF.TURN_ON | CF.TURN_OFF, {}, ["mode", "toggle", "on", "off"]),
        (0, {"hvac_modes": []}, []),
    ],
)
async def test_what_a_climate_entity_offers(
    hass: HomeAssistant, features: int, offer: dict[str, Any], keys: list[str]
) -> None:
    entity = add(
        hass, "climate.a", features=features, capabilities=climate_offer(**offer), state="auto"
    )
    catalog = build(hass, entity)
    assert [c.key for device in catalog.devices for c in device.commands] == keys
    assert [o.reason for o in catalog.left_out] == ([] if keys else ["offers no command"])


@pytest.mark.parametrize(
    ("step", "unit", "ends", "expected"),
    [
        (0.1, "°C", (15, 32), 0.5),
        # Not 0.6, which goes past most whole degrees
        (0.2, "°C", (5, 30), 1),
        (0.3, "°C", (15, 32), 0.6),
        (0.5, "°C", (15, 32), 0.5),
        (1.0, "°C", (15, 32), 1),
        (2, "°C", (15, 32), 2),
        # None: as Home Assistant's dashboards
        (None, "°C", (15, 32), 0.5),
        (None, "°F", (59, 90), 1),
        # Home Assistant shows whole degrees Fahrenheit, and passes a step in Celsius on as it is
        (0.5, "°F", (59, 90), 1),
        (0.1, "°F", (59, 90), 1),
        (2, "°F", (59, 90), 2),
        (0, "°C", (15, 32), 0.5),
        (True, "°C", (15, 32), 0.5),
        (float("nan"), "°C", (15, 32), 0.5),
        # No more steps than a remote can tell apart, no step longer than the range
        (0.5, "°C", (0, 1000), 2),
        # 0.54 / 0.06 comes out just above 9 in floating point: still nine of them, not ten
        (0.06, "°C", (0, 270), 0.54),
        (5, "°C", (5, 8), 3),
    ],
)
def test_the_step_of_a_temperature(
    step: Any, unit: str, ends: tuple[int, int], expected: float
) -> None:
    """The entity's own step, or the least multiple of it that a remote changes it by."""
    offer = {
        "min_temp": ends[0],
        "max_temp": ends[1],
        "target_temp_step": step,
        "temperature_unit": unit,
    }
    assert Climate.from_json(offer).export_step == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ((15, 32), (15, 32)),
        ([7.0, 35.0], (7, 35)),
        ((-23, -15), (-23, -15)),
        ((4.499999, 30.55), (4.5, 30.55)),
        ((32, 15), None),
        ((15, 15.001), None),
        ((-1000, 15), None),
        ((15, 10000), None),
        ((15, None), None),
        ((True, 15), None),
        (("15", "32"), None),
        ((15,), None),
        ((float("nan"), 15), None),
        ((15, float("inf")), None),
        (None, None),
    ],
)
def test_degrees_range(value: Any, expected: tuple[float, float] | None) -> None:
    """12.2 `range` of a temperature: two numbers from -999 to 9999, the lower one first."""
    assert degrees_range(value) == expected


async def test_climate_service_data(hass: HomeAssistant) -> None:
    """A slider's value goes to a step of its range, an option to what it is in Home Assistant."""
    offer = climate_offer(min_temp=15, max_temp=32, target_temp_step=0.1)
    entity = add(hass, "climate.ac", features=AC, capabilities=offer, state="heat")
    (device,) = build(hass, entity).devices
    target, mode, fan = (device.command(key) for key in ("temperature", "mode", "fan_mode"))
    assert target is not None and mode is not None and fan is not None
    # As a remote sends them: thousandths of the range
    for value, degrees in ((0, 15), (0.382, 21.5), (0.353, 21), (0.37, 21.5), (1, 32)):
        assert target.service_data(value, None) == {
            "entity_id": "climate.ac",
            "temperature": degrees,
        }
    for bad in (1.01, -0.1, True, "0.5", None):
        with pytest.raises(CommandError, match="value out of range"):
            target.service_data(bad, None)
    assert mode.service_data("Heat/Cool", None) == {
        "entity_id": "climate.ac",
        "hvac_mode": "heat_cool",
    }
    assert fan.service_data("Turbo", None) == {"entity_id": "climate.ac", "fan_mode": "Turbo"}
    for command, bad in ((mode, "heat_cool"), (mode, "Auto"), (fan, "turbo")):
        with pytest.raises(CommandError, match="value out of range"):
            command.service_data(bad, None)


@pytest.mark.parametrize(("low", "high", "step"), [(15, 32, 0.5), (3, 60, 0.5), (-23, -15, 1)])
async def test_every_step_comes_back(
    hass: HomeAssistant, low: float, high: float, step: float
) -> None:
    """Each step of the range, in thousandths as a remote sends it, is that very temperature."""
    offer = climate_offer(min_temp=low, max_temp=high, target_temp_step=step)
    entity = add(hass, "climate.a", features=AC, capabilities=offer, state="heat")
    target = build(hass, entity).devices[0].command("temperature")
    assert target is not None
    for number in range(int((high - low) / step) + 1):
        degrees = low + number * step
        value = round((degrees - low) / (high - low) * 1000) / 1000
        assert target.service_data(value, None)["temperature"] == degrees


@pytest.mark.parametrize(("high", "last"), [(30.5, 30), (30.8, 30), (31.5, 31), (31, 31)])
async def test_a_range_that_is_no_whole_number_of_steps(
    hass: HomeAssistant, high: float, last: float
) -> None:
    """The range ends with the last whole step the entity takes."""
    offer = climate_offer(min_temp=16, max_temp=high, target_temp_step=1)
    entity = add(hass, "climate.a", features=AC, capabilities=offer, state="heat")
    target = build(hass, entity).devices[0].command("temperature")
    assert target is not None
    assert target.range == (16, last)
    assert target.service_data(1, None)["temperature"] == last
    assert target.service_data(7 / (last - 16), None)["temperature"] == 23


@pytest.mark.parametrize(
    ("unit", "step", "ends", "expected"),
    [
        ("°F", 1, (44.6, 95), (45, 95)),
        ("°F", 0.5, (45, 95), (45, 95)),
        ("°F", None, (60.8, 86.9), (61, 86)),
        ("°F", 1, (-0.4, 50), (0, 50)),
        ("°F", 2, (45, 95), (46, 94)),
        # 45 to 95 °F
        ("°C", 1, (7.2, 35), (8, 35)),
        ("°C", 0.5, (7.2, 35), (7.5, 35)),
        ("°C", 0.1, (7.2, 35), (7.5, 35)),
        ("°C", None, (15.6, 29.4), (16, 29)),
        ("°C", 1, (-17.8, 10), (-17, 10)),
        ("°C", 0.5, (4.5, 30.5), (4.5, 30.5)),
        ("°C", 1, (4.5, 30.5), (5, 30)),
        # In floating point 16.8 / 0.6 comes out just above 28, 32.8 / 0.8 just below 41
        ("°C", 0.6, (16.8, 30), (16.8, 30)),
        ("°C", 0.8, (8, 32.8), (8, 32.8)),
        # 12 * 0.6 comes out just below 7.2
        ("°C", 0.6, (7.2, 30), (7.2, 30)),
        # No two whole steps within it: as it is
        ("°F", 1, (60.2, 61.4), (60.2, 61.4)),
        ("°C", 1, (20.6, 21.7), (20.6, 21.7)),
        ("°C", 5, (5, 8), (5, 8)),
    ],
)
def test_a_range_goes_from_a_whole_step_to_another(
    unit: str,
    step: float | None,
    ends: tuple[float, float],
    expected: tuple[float, float],
) -> None:
    """The steps count from the range's start: from 7.2 °C they would never reach 20."""
    offer = {
        "min_temp": ends[0],
        "max_temp": ends[1],
        "target_temp_step": step,
        "temperature_unit": unit,
    }
    climate = Climate.from_json(offer)
    assert climate.export_range == expected
    assert Climate.from_json(climate.to_json()) == climate


async def test_a_thermostat_of_the_other_unit_goes_to_whole_degrees(hass: HomeAssistant) -> None:
    """One in Fahrenheit, 45 to 95, is 7.2 to 35 °C: it can be set to every whole degree."""
    offer = climate_offer(min_temp=7.2, max_temp=35, target_temp_step=1)
    entity = add(hass, "climate.a", features=AC, capabilities=offer, state="heat")
    target = build(hass, entity).devices[0].command("temperature")
    assert target is not None
    assert (target.range, target.step, target.unit) == ((8, 35), 1, "°C")
    for degrees in range(8, 36):
        value = round((degrees - 8) / 27 * 1000) / 1000
        assert target.service_data(value, hass.states.get("climate.a"))["temperature"] == degrees
    # In a mode that takes less, also to a whole degree
    limits = {"min_temp": 15.6, "max_temp": 29.4, "temperature_unit": "°C"}
    cool = State("climate.a", "cool", limits)
    assert target.service_data(0, cool)["temperature"] == 16
    assert target.service_data(1, cool)["temperature"] == 29


async def test_the_limits_of_a_mode_with_steps_of_half_a_degree(hass: HomeAssistant) -> None:
    """They go to multiples of the slider's step, not to whole degrees."""
    offer = climate_offer(min_temp=7.2, max_temp=35, target_temp_step=0.5)
    entity = add(hass, "climate.a", features=AC, capabilities=offer, state="heat")
    target = build(hass, entity).devices[0].command("temperature")
    assert target is not None
    limits = {"min_temp": 17.2, "max_temp": 28.6, "temperature_unit": "°C"}
    cool = State("climate.a", "cool", limits)
    assert target.service_data(0, cool)["temperature"] == 17.5
    assert target.service_data(1, cool)["temperature"] == 28.5


async def test_a_step_that_another_mode_makes_smaller(hass: HomeAssistant) -> None:
    """The range starts at a whole number of the step it has now, from what the entity offered."""
    offer = climate_offer(min_temp=7.2, max_temp=35, target_temp_step=1)
    entity = add(hass, "climate.a", features=AC, capabilities=offer, state="heat")
    first = build(hass, entity)
    er.async_get(hass).async_update_entity(
        "climate.a", capabilities={**offer, "min_temp": 15.6, "target_temp_step": 0.5}
    )
    target = build(hass, entity, profiles=first.profiles).devices[0].command("temperature")
    assert target is not None
    assert (target.range, target.step) == ((7.5, 35), 0.5)


async def test_a_thermostat_in_fahrenheit_goes_to_whole_degrees(hass: HomeAssistant) -> None:
    """One that starts at 44.6 °F (7 °C) can be set to every whole degree it takes."""
    hass.config.units = US_CUSTOMARY_SYSTEM
    offer = climate_offer(min_temp=44.6, max_temp=95, target_temp_step=0.5)
    entity = add(hass, "climate.a", features=AC, capabilities=offer, state="heat")
    target = build(hass, entity).devices[0].command("temperature")
    assert target is not None
    assert (target.range, target.step, target.unit) == ((45, 95), 1, "°F")
    for degrees in range(45, 96):
        value = round((degrees - 45) / 50 * 1000) / 1000
        assert target.service_data(value, hass.states.get("climate.a"))["temperature"] == degrees
    # In a mode that takes less, also to a whole degree
    limits = {"min_temp": 60.8, "max_temp": 85.1, "temperature_unit": "°F"}
    cool = State("climate.a", "cool", limits)
    assert target.service_data(0, cool)["temperature"] == 61
    assert target.service_data(1, cool)["temperature"] == 85


async def test_a_last_step_that_comes_out_just_below(hass: HomeAssistant) -> None:
    """(34.8 - 6.6) / 0.6 is just below a whole number in floating point: the range's end is a step."""
    offer = climate_offer(min_temp=6.6, max_temp=34.8, target_temp_step=0.6)
    entity = add(hass, "climate.a", features=AC, capabilities=offer, state="heat")
    target = build(hass, entity).devices[0].command("temperature")
    assert target is not None
    assert target.range == (6.6, 34.8)
    assert target.service_data(1, None)["temperature"] == 34.8


async def test_a_range_without_two_whole_steps(hass: HomeAssistant) -> None:
    """Such a range stays as it is, and its highest value is the last step from its start."""
    offer = climate_offer(min_temp=20.2, max_temp=21.9, target_temp_step=1)
    entity = add(hass, "climate.a", features=AC, capabilities=offer, state="heat")
    target = build(hass, entity).devices[0].command("temperature")
    assert target is not None
    assert target.range == (20.2, 21.9)
    assert target.service_data(1, hass.states.get("climate.a"))["temperature"] == 21.2


async def test_an_offer_that_changes_with_the_mode(hass: HomeAssistant) -> None:
    """What was offered stays, so the catalog does not change with every mode."""
    entity = add(hass, "climate.ac", features=AC, capabilities=climate_offer(), state="cool")
    first = build(hass, entity)
    er.async_get(hass).async_update_entity(
        "climate.ac",
        supported_features=CF.TARGET_TEMPERATURE,
        capabilities={
            "hvac_modes": ["off", "auto", "heat"],
            "min_temp": 10,
            "max_temp": 28,
            "target_temp_step": 0.5,
        },
    )
    hass.states.async_set(
        "climate.ac", "heat", {"min_temp": 10, "max_temp": 28, "temperature_unit": "°C"}
    )
    second = build(hass, entity, profiles=first.profiles)
    (device,) = second.devices
    target, mode, fan = (device.command(key) for key in ("temperature", "mode", "fan_mode"))
    assert target is not None and mode is not None and fan is not None
    assert (target.range, target.step) == ((10, 30), 0.5)
    assert mode.options == ("Off", "Heat", "Cool", "Heat/Cool", "Auto", "Dry", "Fan only")
    assert fan.options == ("auto", "low", "Turbo")
    assert device.command("toggle") is not None
    # A target outside what the entity takes in this mode goes to its nearest end
    state = hass.states.get("climate.ac")
    assert target.service_data(1, state)["temperature"] == 28
    assert target.service_data(0.5, state)["temperature"] == 20
    cool = State("climate.ac", "cool", {"min_temp": 17, "max_temp": 30, "temperature_unit": "°C"})
    assert target.service_data(0, cool)["temperature"] == 17
    # Back in the first mode: nothing changes, and nothing is lost over a restart
    er.async_get(hass).async_update_entity(
        "climate.ac", supported_features=AC, capabilities=climate_offer()
    )
    stored = {key: Profile.from_json(profile.to_json()) for key, profile in second.profiles.items()}
    assert stored == second.profiles
    assert build(hass, entity, profiles=stored).to_json() == second.to_json()
    # Not there: as stored
    er.async_get(hass).async_update_entity("climate.ac", supported_features=0, capabilities=None)
    hass.states.async_set("climate.ac", "unavailable")
    assert build(hass, entity, profiles=stored).to_json() == second.to_json()


async def test_fan_modes_that_got_other_names(hass: HomeAssistant) -> None:
    """Those offered now all have a place among the 16; the oldest of the others give theirs."""
    old, new = ([f"{name}{n}" for n in range(9)] for name in ("Speed ", "speed_"))
    entity = add(
        hass, "climate.ac", features=AC, capabilities=climate_offer(fan_modes=old), state="cool"
    )
    first = build(hass, entity)
    er.async_get(hass).async_update_entity("climate.ac", capabilities=climate_offer(fan_modes=new))
    second = build(hass, entity, profiles=first.profiles)
    fan = second.devices[0].command("fan_mode")
    assert fan is not None
    assert fan.options == (*old[2:], *new)
    assert build(hass, entity, profiles=second.profiles).to_json() == second.to_json()


async def test_a_mode_without_a_target(hass: HomeAssistant) -> None:
    """An offer without a range keeps the one it had, and the other way round."""
    entity = add(hass, "climate.ac", features=AC, capabilities=climate_offer(), state="cool")
    first = build(hass, entity)
    none = climate_offer(min_temp=None, max_temp=None, target_temp_step=None)
    er.async_get(hass).async_update_entity("climate.ac", capabilities=none)
    second = build(hass, entity, profiles=first.profiles)
    assert second.to_json() == first.to_json()
    empty = {entity.id: Profile(climate=Climate())}
    er.async_get(hass).async_update_entity("climate.ac", capabilities=climate_offer())
    assert build(hass, entity, profiles=empty).to_json() == first.to_json()
    # A profile stored before the climate entities (none is, but it would do no harm)
    old = {entity.id: Profile.from_json({"features": 0})}
    assert build(hass, entity, profiles=old).to_json() == first.to_json()


async def test_the_unit_of_the_temperatures(hass: HomeAssistant) -> None:
    """The unit the entity wrote its range in; ranges in two units are never joined."""
    entity = add(hass, "climate.ac", features=AC, capabilities=climate_offer(), state=None)
    hass.states.async_set("climate.ac", "cool", {"temperature_unit": "°C"})
    first = build(hass, entity)
    hass.config.units = US_CUSTOMARY_SYSTEM
    # Not written again yet: its range is still in the old unit
    assert build(hass, entity, profiles=first.profiles).to_json() == first.to_json()
    er.async_get(hass).async_update_entity(
        "climate.ac", capabilities=climate_offer(min_temp=63, max_temp=86)
    )
    limits = {"min_temp": 63, "max_temp": 86, "temperature_unit": "°F"}
    hass.states.async_set("climate.ac", "cool", limits)
    (device,) = build(hass, entity, profiles=first.profiles).devices
    target = device.command("temperature")
    assert target is not None
    assert (target.range, target.step, target.unit) == ((63, 86), 1, "°F")
    # A catalog in the old unit is not held to limits in the new one; the bridge refuses the
    # command (test_a_temperature_in_the_old_unit)
    old = first.devices[0].command("temperature")
    assert old is not None
    assert old.service_data(0, hass.states.get("climate.ac"))["temperature"] == 17
    # Without a state to tell it, Home Assistant's own unit
    hass.states.async_remove("climate.ac")
    target = build(hass, entity).devices[0].command("temperature")
    assert target is not None
    assert target.unit == "°F"


async def test_commands_follow_the_profile(hass: HomeAssistant) -> None:
    """Only what the entity offers becomes a command; an entity offering nothing stays out."""
    plain = add(hass, "light.plain", capabilities={"supported_color_modes": ["onoff"]})
    switch = add(hass, "switch.kettle")
    toggle = add(hass, "input_boolean.guest_mode")
    fan = add(
        hass,
        "fan.ceiling",
        features=FanEntityFeature.SET_SPEED | FanEntityFeature.TURN_ON | FanEntityFeature.TURN_OFF,
    )
    cover = add(
        hass,
        "cover.blind",
        features=CoverEntityFeature.OPEN
        | CoverEntityFeature.CLOSE
        | CoverEntityFeature.SET_POSITION,
    )
    bare = add(hass, "cover.bare")
    catalog = build(hass, plain, switch, toggle, fan, cover, bare)
    keys = {d.key: [c.key for c in d.commands] for d in catalog.devices}
    assert keys[plain.id] == ["toggle", "on", "off"]
    assert keys[switch.id] == ["toggle", "on", "off"]
    assert keys[toggle.id] == ["toggle", "on", "off"]
    assert keys[fan.id] == ["toggle", "on", "off", "speed_up", "speed_down", "speed"]
    assert keys[cover.id] == ["open", "close", "position"]
    assert bare.id not in keys
    assert [(o.entity, o.reason) for o in catalog.left_out] == [("cover.bare", "offers no command")]
    device = catalog.device(cover.id)
    assert device is not None
    assert device.group == "cover"


async def test_a_media_player(hass: HomeAssistant) -> None:
    """Power, steps, mute, volume, transport keys and Input as a select of the sources."""
    sources = ["HDMI 1", "HDMI 2", "HDMI 1", "", "x" * 32, "Bad <tag>"] + [
        f"App {n}" for n in range(20)
    ]
    tv = add(hass, "media_player.tv", features=TV_FEATURES, capabilities={"source_list": sources})
    (device,) = build(hass, tv).devices
    assert [c.key for c in device.commands] == [
        "toggle",
        "on",
        "off",
        "volume_up",
        "volume_down",
        "mute",
        "volume",
        "play_pause",
        "play",
        "pause",
        "stop",
        "next",
        "previous",
        "input",
    ]
    names = [c.name for c in device.commands]
    assert names[:6] == ["PowerToggle", "PowerOn", "PowerOff", "VolumeUp", "VolumeDown", "Mute"]
    mute = device.command("mute")
    assert mute is not None
    assert mute.to_json() == {
        "key": "mute",
        "name": "Mute",
        "label": "Mute",
        "kind": "switch",
        "class": "toggle",
        "stateField": "muted",
    }
    # Options: 1 to 31 bytes of UTF-8, no < or >, distinct, 16 at most, in the source list's order
    source = device.command("input")
    assert source is not None
    assert source.options[:3] == ("HDMI 1", "HDMI 2", "App 0")
    assert len(source.options) == 16
    assert source.to_json()["class"] == "input"
    assert source.to_json()["stateField"] == "input"
    # Sources none of which the Hub can take: no Input command
    radio = add(
        hass, "media_player.radio", features=MP.SELECT_SOURCE, capabilities={"source_list": [""]}
    )
    assert [o.entity for o in build(hass, radio).left_out] == ["media_player.radio"]


async def test_service_data(hass: HomeAssistant) -> None:
    """12.4: a slider's value from 0 to 1, a select's value among the options, mute toggles."""
    tv = add(
        hass, "media_player.tv", features=TV_FEATURES, capabilities={"source_list": ["HDMI 1"]}
    )
    light = add(hass, "light.desk", capabilities={"supported_color_modes": ["brightness"]})
    catalog = build(hass, tv, light)
    tv_device = catalog.device(tv.id)
    light_device = catalog.device(light.id)
    assert tv_device is not None and light_device is not None
    volume = tv_device.command("volume")
    source = tv_device.command("input")
    mute = tv_device.command("mute")
    brightness = light_device.command("brightness")
    step = light_device.command("bright_down")
    assert volume and source and mute and brightness and step
    assert volume.service_data(0.25, None) == {"entity_id": "media_player.tv", "volume_level": 0.25}
    assert brightness.service_data(0.6, None) == {"entity_id": "light.desk", "brightness_pct": 60}
    assert step.service_data(None, None) == {"entity_id": "light.desk", "brightness_step_pct": -10}
    assert source.service_data("HDMI 1", None)["source"] == "HDMI 1"
    muted = State("media_player.tv", "on", {"is_volume_muted": True})
    assert mute.service_data(None, muted)["is_volume_muted"] is False
    assert mute.service_data(None, None)["is_volume_muted"] is True
    for bad in (1.5, -0.1, True, "0.5", None):
        with pytest.raises(CommandError, match="value out of range"):
            volume.service_data(bad, None)
    for bad in ("HDMI 9", 1, None):
        with pytest.raises(CommandError, match="value out of range"):
            source.service_data(bad, None)


async def test_profile_kept_while_not_reliable(hass: HomeAssistant) -> None:
    """A media player that is off or unavailable keeps the commands it had (advisor point 1)."""
    tv = add(hass, "media_player.tv", features=TV_FEATURES, capabilities={"source_list": ["A"]})
    first = build(hass, tv)
    stored = first.profiles[tv.id]
    assert stored == Profile(features=TV_FEATURES, brightness=False, sources=("A",))
    assert Profile.from_json(stored.to_json()) == stored
    # Off: the integration drops its sources and most features
    entry = er.async_get(hass).async_update_entity(
        tv.entity_id, supported_features=int(MP.TURN_ON), capabilities=None
    )
    for state in ("off", "standby", "unavailable", "unknown", None):
        if state is None:
            hass.states.async_remove(tv.entity_id)
        else:
            hass.states.async_set(tv.entity_id, state)
        again = build(hass, entry, profiles={tv.id: stored})
        assert again.to_json() == first.to_json(), state
    # On again with fewer sources: the registry wins
    hass.states.async_set(tv.entity_id, "on")
    later = build(hass, entry, profiles={tv.id: stored})
    assert [c.key for c in later.devices[0].commands] == ["on"]
    # Without a stored profile the registry is all there is
    hass.states.async_set(tv.entity_id, "off")
    assert [c.key for c in build(hass, entry).devices[0].commands] == ["on"]


def test_reliable() -> None:
    assert reliable(State("light.a", "off"))
    assert reliable(State("media_player.tv", "playing"))
    assert not reliable(State("media_player.tv", "off"))
    assert not reliable(State("light.a", "unavailable"))
    assert not reliable(None)


async def test_scenes_scripts_and_buttons_per_area(hass: HomeAssistant) -> None:
    """12.2: one device per area, one `action` command each, keyed by registry id."""
    living = ar.async_get(hass).async_create("Living room")
    movie = add(hass, "scene.movie", name="Movie", area_id=living.id)
    dinner = add(hass, "script.dinner", name="Dinner", area_id=living.id)
    doorbell = add(hass, "button.doorbell", name="Ring", state=None)
    catalog = build(hass, movie, dinner, doorbell)
    living_device = catalog.device(f"area:{living.id}:run")
    other = catalog.device("area:none:run")
    assert living_device is not None and other is not None
    assert (living_device.name, living_device.group, living_device.area) == (
        "Actions Living room",
        "scene",
        "Living room",
    )
    assert living_device.state is False
    assert [(c.key, c.name, c.label, c.command_class) for c in living_device.commands] == [
        (dinner.id, "Dinner", "Dinner", "action"),
        (movie.id, "Movie", "Movie", "action"),
    ]
    assert [(c.domain, c.service) for c in living_device.commands] == [
        ("script", "turn_on"),
        ("scene", "turn_on"),
    ]
    assert (other.name, other.area) == ("Actions", None)
    assert other.commands[0].service == "press"


async def test_area_from_the_device(hass: HomeAssistant) -> None:
    """An entity without its own area is in its device's area."""
    kitchen = ar.async_get(hass).async_create("Kitchen")
    entry = MockConfigEntry(domain="demo")
    entry.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={("demo", "kettle")}, name="Kettle"
    )
    dr.async_get(hass).async_update_device(device.id, area_id=kitchen.id)
    switch = er.async_get(hass).async_get_or_create(
        "switch", "demo", "kettle", device_id=device.id, original_name="Kettle"
    )
    (built,) = build(hass, switch).devices
    assert built.area == "Kitchen"


async def test_area_of_a_child_device(hass: HomeAssistant) -> None:
    """An outlet of a power strip is in the strip's area; a button's group stays where it was."""
    garage = ar.async_get(hass).async_create("Garage")
    owner = MockConfigEntry(domain="demo")
    owner.add_to_hass(hass)
    devices = dr.async_get(hass)
    strip = devices.async_get_or_create(
        config_entry_id=owner.entry_id, identifiers={("demo", "strip")}, name="Power strip"
    )
    devices.async_update_device(strip.id, area_id=garage.id)
    outlet = devices.async_get_or_create_child(
        config_entry_id=owner.entry_id,
        identifiers={("demo", "outlet")},
        name="Outlet 1",
        parent_device_id=strip.id,
    )
    registry = er.async_get(hass)
    switch = registry.async_get_or_create(
        "switch", "demo", "outlet", device_id=outlet.id, original_name="Outlet"
    )
    reset = registry.async_get_or_create(
        "button", "demo", "reset", device_id=outlet.id, original_name="Reset"
    )
    catalog = build(hass, switch, reset)
    assert catalog.device(switch.id).area == "Garage"
    # Its key holds the area: another one would lose the keys bound to it on the Hub
    assert catalog.device("area:none:run") is not None


async def test_stored_names_win(hass: HomeAssistant) -> None:
    """12.2: a command's name never changes; a new one may not take a stored one."""
    movie = add(hass, "scene.movie", name="Film")
    party = add(hass, "scene.party", name="Movie")
    key = "area:none:run"
    catalog = build(hass, movie, party, names={key: {movie.id: "Movie"}})
    device = catalog.device(key)
    assert device is not None
    assert {(c.key, c.name, c.label) for c in device.commands} == {
        (movie.id, "Movie", "Film"),
        (party.id, "Movie 2", "Movie"),
    }
    # A name kept for a command that left the export stays taken
    catalog = build(hass, party, names={key: {"0" * 32: "Movie"}})
    device = catalog.device(key)
    assert device is not None
    assert [c.name for c in device.commands] == ["Movie 2"]
    light = add(hass, "light.lamp")
    catalog = build(hass, light, names={light.id: {"toggle": "Toggle"}})
    command = catalog.devices[0].command("toggle")
    assert command is not None
    assert command.name == "Toggle"
    assert catalog.names()[light.id]["on"] == "PowerOn"


async def test_device_names(hass: HomeAssistant) -> None:
    """Names follow Home Assistant, cleaned; one name per device, the area tells them apart."""
    bedroom = ar.async_get(hass).async_create("Bedroom")
    first = add(hass, "light.lamp_1", name="Lamp")
    second = add(hass, "light.lamp_2", name="lamp", area_id=bedroom.id)
    third = add(hass, "light.lamp_3", name="Lamp")
    odd = add(hass, "switch.odd", name="  <Odd>\tswitch  ")
    long = add(hass, "switch.long", name="é" * 40)
    long_too = add(hass, "switch.long_too", name="é" * 40)
    devices = build(hass, first, second, third, odd, long, long_too).devices
    names = {d.key: d.name for d in devices}
    assert names[long_too.id] == "é" * 30 + " 2"
    assert sorted(names[e.id] for e in (first, second, third)) == [
        "Lamp",
        "Lamp 2",
        "lamp (Bedroom)",
    ]
    assert names[odd.id] == "Odd switch"
    assert names[long.id] == "é" * 31
    assert len(names[long.id].encode()) <= 63


@pytest.mark.parametrize(
    ("area_name", "second"),
    [
        ("W" * 51, "Lamp (" + "W" * 51 + ")"),
        # Nothing, or next to nothing, of the name would be left
        ("W" * 57, "Lamp 2"),
        ("Комната для гостей на втором этаже", "Lamp 2"),
        ("W" * 90, "Lamp 2"),
    ],
)
async def test_two_of_a_name_in_an_area_with_a_long_name(
    hass: HomeAssistant, area_name: str, second: str
) -> None:
    """12.2: a device's name has at most 63 bytes, or the Hub refuses the whole catalog."""
    area = ar.async_get(hass).async_create(area_name)
    one = add(hass, "light.lamp", name="Lamp", area_id=area.id)
    two = add(hass, "light.lamp_2", name="Lamp", area_id=area.id)
    names = [device.name for device in build(hass, one, two).devices]
    assert names == ["Lamp", second]


def on_device(
    hass: HomeAssistant, entity_id: str, device_name: str, original_name: str, **kwargs: Any
) -> er.RegistryEntry:
    """Register an entity named after its device (`has_entity_name`), as most integrations do."""
    entry = MockConfigEntry(domain="demo")
    entry.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={("demo", entity_id)}, name=device_name
    )
    domain, object_id = entity_id.split(".")
    registry = er.async_get(hass)
    created = registry.async_get_or_create(
        domain,
        "demo",
        object_id,
        suggested_object_id=object_id,
        device_id=device.id,
        has_entity_name=True,
        original_name=original_name,
    )
    if kwargs:
        created = registry.async_update_entity(created.entity_id, **kwargs)
    hass.states.async_set(created.entity_id, "on")
    return created


async def test_a_name_the_user_set_wins(hass: HomeAssistant) -> None:
    """A name set on the entity is taken alone; without one, the device's name comes first."""
    shelly = "Shelly 1 Gen4 - Pedonale"
    named = on_device(hass, "switch.gate", shelly, "Switch 0", name="Switch Pedonale")
    plain = on_device(hass, "switch.garage", "Shelly Garage", "Switch 0")
    blank = on_device(hass, "switch.blank", "Shelly Blank", "Relay", name=" <\t> ")
    names = {d.key: d.name for d in build(hass, named, plain, blank).devices}
    assert names == {
        named.id: "Switch Pedonale",
        plain.id: "Shelly Garage Switch 0",
        # A set name that cleans to nothing: the full name, as Home Assistant shows it
        blank.id: "Shelly Blank",
    }


async def test_a_name_the_user_set_that_clashes(hass: HomeAssistant) -> None:
    """Two entities the user named alike: the area tells them apart, as for any name."""
    kitchen = ar.async_get(hass).async_create("Kitchen")
    first = on_device(hass, "light.ceiling_1", "Shelly A", "Light", name="Ceiling")
    second = on_device(
        hass, "light.ceiling_2", "Shelly B", "Light", name="Ceiling", area_id=kitchen.id
    )
    names = sorted(d.name for d in build(hass, first, second).devices)
    assert names == ["Ceiling", "Ceiling (Kitchen)"]


async def test_grouped_labels_follow_the_name_rule(hass: HomeAssistant) -> None:
    """A button of a device is labelled with its set name alone; stored command names stay."""
    doorbell = on_device(hass, "button.ring", "Doorbell", "Ring")
    named = on_device(hass, "button.chime", "Doorbell", "Chime", name="Front chime")
    key = "area:none:run"
    (device,) = build(hass, doorbell, named).devices
    assert device.name == "Actions"
    assert {(c.key, c.name, c.label) for c in device.commands} == {
        (doorbell.id, "Doorbell Ring", "Doorbell Ring"),
        (named.id, "Front chime", "Front chime"),
    }
    # The Hub keeps a command's first name (12.2): a new label changes only the label
    stored = {key: {doorbell.id: "Doorbell Ring"}}
    er.async_get(hass).async_update_entity(doorbell.entity_id, name="Bell")
    doorbell = er.async_get(hass).async_get(doorbell.entity_id)
    assert doorbell is not None
    (device,) = build(hass, doorbell, named, names=stored).devices
    command = device.command(doorbell.id)
    assert command is not None
    assert (command.name, command.label) == ("Doorbell Ring", "Bell")


def hub_device(
    device_id: str, name: str, key: str | None = None, *, exported: bool = True
) -> Device:
    """A device of the Hub; with `key`, a `HomeAssistant` device (12.3)."""
    return Device(
        id=device_id,
        name=name,
        type="HomeAssistant" if key else "IR",
        manufacturer="",
        model="",
        control_port=0,
        commands=(),
        ha_key=key,
        ha_exported=key is not None and exported,
    )


async def test_hub_names_are_taken(hass: HomeAssistant) -> None:
    """12.2: a name may not be another Hub device's name or id; the area, then a number."""
    living = ar.async_get(hass).async_create("Living room")
    soundbar = add(hass, "switch.soundbar", name="SOUNDBAR", area_id=living.id)
    gate = add(hass, "switch.gate", name="Gate")
    lamp = add(hass, "switch.lamp", name="Old name")
    number = add(hass, "switch.number", name="70321499")
    hub = [
        hub_device("70321457", "Soundbar"),
        # Leaving the export, maybe kept on the Hub (12.3): its name stays taken
        hub_device("70321480", "gate", "0" * 32),
        # The lamp's own device: its name is free for it
        hub_device("70321481", "Old name", lamp.id),
        hub_device("70321499", "Something", "1" * 32),
    ]
    catalog = build(hass, soundbar, gate, lamp, number, hub_devices=hub)
    names = {d.key: d.name for d in catalog.devices}
    assert names == {
        soundbar.id: "SOUNDBAR (Living room)",
        gate.id: "Gate 2",
        lamp.id: "Old name",
        number.id: "70321499 2",
    }
    # Grouped devices too
    scene = add(hass, "scene.movie", name="Movie")
    (device,) = build(hass, scene, hub_devices=[hub_device("7", "Actions")]).devices
    assert device.name == "Actions 2"


async def test_kept_devices_take_room(hass: HomeAssistant) -> None:
    """12.3: the 64 count the Home Assistant devices the Hub keeps as not exported."""
    switches = [add(hass, f"switch.s{n:02}", name=f"Switch {n:02}") for n in range(63)]
    kept = [hub_device(str(n), f"Kept {n}", f"{n:032x}", exported=False) for n in range(3)]
    # One the catalog lists again is not kept: it is the entry's device
    kept.append(hub_device("9", "Switch 00", switches[0].id, exported=False))
    catalog = build(hass, *switches, hub_devices=kept)
    assert len(catalog.devices) == 61
    assert [(o.entity, o.reason) for o in catalog.left_out] == [
        (f"Switch {n}", "more than 64 devices with the 3 the Hub keeps as not exported")
        for n in (61, 62)
    ]


async def test_grouped_labels_that_would_repeat(hass: HomeAssistant) -> None:
    """Two buttons named alike keep their devices' names in their labels."""
    nas = on_device(hass, "button.nas_restart", "NAS", "Restart", name="Restart")
    router = on_device(hass, "button.router_restart", "Router", "Restart", name="restart")
    other = on_device(hass, "button.doorbell", "Door", "Ring", name="Chime")
    (device,) = build(hass, nas, router, other).devices
    assert {(c.key, c.name, c.label) for c in device.commands} == {
        (nas.id, "NAS Restart", "NAS Restart"),
        (router.id, "Router restart", "Router restart"),
        (other.id, "Chime", "Chime"),
    }


def test_clean_text_and_keys() -> None:
    assert clean_text("a\x00b\x7fc") == "a b c"
    assert clean_text("x" * 70) == "x" * 63
    assert clean_text("€" * 30, 31) == "€" * 10
    # A lone surrogate is no UTF-8: cleaned out of a name, never an option
    assert clean_text("TV \udcff") == "TV"
    assert _options(["HDMI \udcff", "HDMI 1"]) == ("HDMI 1",)
    assert grouped_key("living_room") == "area:living_room:run"
    assert grouped_key(None) == "area:none:run"
    long = grouped_key("a" * 60)
    assert long.startswith("area:") and len(long) == len("area::run") + 16


async def test_what_cannot_be_exported(hass: HomeAssistant) -> None:
    """Unknown ids, this integration's own entities, other domains and disabled entities."""
    own = add(hass, "switch.hub_thing", platform=DOMAIN)
    sensor = add(hass, "sensor.temperature")
    disabled = add(hass, "switch.off_duty")
    er.async_get(hass).async_update_entity(
        disabled.entity_id, disabled_by=er.RegistryEntryDisabler.USER
    )
    catalog = build_catalog(
        hass,
        instance=INSTANCE,
        export=["0" * 32, own.id, sensor.id, disabled.id, own.id],
        names={},
        profiles={},
    )
    assert catalog.devices == ()
    assert [(o.entity, o.reason) for o in catalog.left_out] == [
        ("0" * 32, "not in the entity registry"),
        ("switch.hub_thing", "cannot be exported"),
        ("sensor.temperature", "cannot be exported"),
        ("switch.off_duty", "disabled"),
    ]


async def test_limits(hass: HomeAssistant) -> None:
    """64 devices, 24 commands per grouped device; the size as sent."""
    switches = [add(hass, f"switch.s{n:02}", name=f"Switch {n:02}") for n in range(66)]
    catalog = build(hass, *switches)
    assert len(catalog.devices) == 64
    # Named as the user will read them in the preview
    assert [(o.entity, o.reason) for o in catalog.left_out] == [
        ("Switch 64", "more than 64 devices"),
        ("Switch 65", "more than 64 devices"),
    ]
    scenes = [add(hass, f"scene.s{n:02}", name=f"Scene {n:02}") for n in range(26)]
    catalog = build(hass, *scenes)
    assert len(catalog.devices[0].commands) == 24
    assert [o.entity for o in catalog.left_out] == ["scene.s24", "scene.s25"]
    # Measured with this format (12.2 Size): well under the frame limit
    assert build(hass, *switches[:64]).size < MAX_FRAME
