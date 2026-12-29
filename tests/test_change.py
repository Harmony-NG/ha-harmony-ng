"""A slider changed by a step (`by`, API.md 12.4): the sum, its limits, and quick presses."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from math import ceil
import time
from typing import Any

import pytest
from pytest_homeassistant.common import async_mock_service, setup_test_component_platform

from custom_components.harmony_ng.change import changed, service_value
from custom_components.harmony_ng.export import CommandError, ExportCommand
from homeassistant.components.climate import ClimateEntity, ClimateEntityFeature, HVACMode
from homeassistant.components.cover import CoverEntityFeature
from homeassistant.components.fan import FanEntityFeature
from homeassistant.components.media_player import MediaPlayerEntityFeature
from homeassistant.const import UnitOfTemperature
from homeassistant.core import HomeAssistant, ServiceCall, State
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from homeassistant.util.color import color_temperature_to_hs
from homeassistant.util.percentage import percentage_to_ranged_value, ranged_value_to_percentage
from homeassistant.util.unit_system import US_CUSTOMARY_SYSTEM

from .bridge_hub import FakeBridgeHub
from .test_bridge import acked, bridge, lamp, later, set_up, until  # noqa: F401
from .test_export import add, build, light_modes

OFFER: Mapping[str, Any] = {
    "hvac_modes": ["heat", "off"],
    "min_temp": 15,
    "max_temp": 32,
    "target_temp_step": 0.5,
}
SLIDERS: Mapping[str, tuple[str, int, Mapping[str, Any]]] = {
    "brightness": ("light.desk", 0, {"supported_color_modes": ["brightness"]}),
    "color_temp": ("light.desk", 0, light_modes("color_temp", "hs", ends=(2202, 6535))),
    "speed": ("fan.desk", FanEntityFeature.SET_SPEED, {}),
    "position": ("cover.desk", CoverEntityFeature.SET_POSITION, {}),
    "volume": ("media_player.desk", MediaPlayerEntityFeature.VOLUME_SET, {}),
    "temperature": ("climate.desk", 1, OFFER),
}


def slider(
    hass: HomeAssistant, key: str, capabilities: Mapping[str, Any] | None = None
) -> ExportCommand:
    """Return the slider `key` as the catalog of a Hub with `ha_value_by` has it."""
    entity_id, features, offered = SLIDERS[key]
    entity = add(hass, entity_id, features=features, capabilities=dict(capabilities or offered))
    (device,) = build(hass, entity, light_color=True, value_by=True).devices
    command = device.command(key)
    assert command is not None
    return command


THIRDS = {"percentage_step": 100 / 3}


@pytest.mark.parametrize(
    ("key", "state", "attributes", "by", "expected"),
    [
        ("brightness", "on", {"brightness": 128}, 10, 60),
        ("brightness", "on", {"brightness": 128}, -10, 40),
        ("brightness", "on", {"brightness": 26}, 1, 11),
        ("brightness", "on", {"brightness": 250}, 10, 100),
        # "-" to nothing switches it off, as Brightness - does
        ("brightness", "on", {"brightness": 13}, -10, 0),
        ("brightness", "off", {"brightness": None}, 10, 10),
        ("brightness", "off", {"brightness": None}, -10, 0),
        ("color_temp", "on", {"color_temp_kelvin": 2702}, 200, 2902),
        ("color_temp", "on", {"color_temp_kelvin": 2300}, -200, 2202),
        ("color_temp", "on", {"color_temp_kelvin": 6500}, 200, 6535),
        # Three speeds: less than one is one, and never the same one again
        ("speed", "on", {"percentage": 33, **THIRDS}, 10, 66),
        ("speed", "on", {"percentage": 66, **THIRDS}, 10, 100),
        ("speed", "on", {"percentage": 100, **THIRDS}, -10, 66),
        ("speed", "on", {"percentage": 66, **THIRDS}, -10, 33),
        ("speed", "on", {"percentage": 33, **THIRDS}, 67, 100),
        ("speed", "on", {"percentage": 33, **THIRDS}, 60, 100),
        ("speed", "on", {"percentage": 40, "percentage_step": 1}, 10, 50),
        # More speeds than whole percents
        ("speed", "on", {"percentage": 33, "percentage_step": 0.3}, 1, 34),
        ("speed", "on", {"percentage": 40}, 10, 50),
        ("speed", "off", {"percentage": 40, **THIRDS}, 10, 33),
        ("position", "open", {"current_position": 95}, 10, 100),
        ("position", "open", {"current_position": 40}, -15, 25),
        ("volume", "playing", {"volume_level": 0.33}, 2, 0.35),
        ("volume", "playing", {"volume_level": 0.33}, -5, 0.28),
        ("temperature", "heat", {"temperature": 21.5}, 1, 22.5),
        ("temperature", "heat", {"temperature": 21.5}, -1, 20.5),
        # Off keeps its target, which is all that changes
        ("temperature", "off", {"temperature": 21.5}, 0.5, 22),
        ("temperature", "heat", {"temperature": 21.5}, 0.1, 22),
        ("temperature", "heat", {"temperature": 31.5}, 1, 32),
        # 70 °F, set to 21 °C: from 21, the step the Hub was told
        ("temperature", "heat", {"temperature": 21.1}, 1, 22),
        ("temperature", "heat", {"temperature": 22.8}, -1, 22),
        # Set to 18 °C, the lowest it takes now, and shown as 17.8: it stays there, no error
        ("temperature", "heat", {"temperature": 17.8, "min_temp": 17.8, "max_temp": 32}, -1, 18),
        # Half a degree from what it shows: 23 and 22.5 are both 73 °F
        ("temperature", "heat", {"temperature": 22.8}, -0.5, 22.3),
        # A frost target counts from the end of the range, where the slider shows it
        ("temperature", "heat", {"temperature": 7}, 1, 16),
        # What the present mode takes, not the whole range
        ("temperature", "heat", {"temperature": 27.5, "min_temp": 16, "max_temp": 28}, 1, 28),
        # A mode from 61 to 85 °F: it ends at the last whole step within
        ("temperature", "heat", {"temperature": 28.5, "min_temp": 16.1, "max_temp": 29.4}, 5, 29),
        ("temperature", "heat", {"temperature": 18, "min_temp": 16.1, "max_temp": 29.4}, -5, 16.5),
    ],
)
async def test_a_step(
    hass: HomeAssistant,
    key: str,
    state: str,
    attributes: dict[str, Any],
    by: float,
    expected: float,
) -> None:
    command = slider(hass, key)
    now = State(command.entity_id, state, attributes)
    assert service_value(command, changed(command, by, now, None)) == expected


@pytest.mark.parametrize(
    ("attributes", "by"),
    [
        ({"temperature": 7}, -1),
        ({"temperature": 35}, 1),
        # Left from heating, in a mode that takes less
        ({"temperature": 30, "min_temp": 16, "max_temp": 28}, 1),
    ],
)
async def test_past_the_end_of_the_range(
    hass: HomeAssistant, attributes: dict[str, Any], by: float
) -> None:
    """A step never moves the target the other way."""
    command = slider(hass, "temperature")
    with pytest.raises(CommandError, match="already past the end of its range"):
        changed(command, by, State(command.entity_id, "heat", attributes), None)


@pytest.mark.parametrize("speeds", [3, 6, 29, 53, 58, 74, 97, 99])
async def test_every_speed_is_reached(hass: HomeAssistant, speeds: int) -> None:
    """Home Assistant rounds a speed's percentage down: no press may give the same speed again."""
    command = slider(hass, "speed")
    all_speeds = (1, speeds)
    for by in (1, -1):
        speed = 1 if by > 0 else speeds
        while speed != (speeds if by > 0 else 1):
            told = ranged_value_to_percentage(all_speeds, speed)
            state = State("fan.desk", "on", {"percentage": told, "percentage_step": 100 / speeds})
            sent = service_value(command, changed(command, by, state, None))
            after = ceil(percentage_to_ranged_value(all_speeds, sent))
            assert after == speed + by, (told, sent)
            speed = after


async def test_the_white_mixed_from_colours(hass: HomeAssistant) -> None:
    """A light without a white of its own tells it by its colour."""
    command = slider(hass, "color_temp", light_modes("rgb"))
    modes = {"supported_color_modes": ["rgb"], "color_mode": "rgb"}
    white = State("light.desk", "on", {**modes, "hs_color": color_temperature_to_hs(3000)})
    assert changed(command, 200, white, None) == 3200
    red = State("light.desk", "on", {**modes, "hs_color": (0, 100)})
    with pytest.raises(CommandError, match="tells no present value"):
        changed(command, 200, red, None)


@pytest.mark.parametrize("key", ["brightness", "color_temp", "speed", "position", "volume",
                                 "temperature"])  # fmt: skip
async def test_no_present_value(hass: HomeAssistant, key: str) -> None:
    """Nothing to count from: an error, never a guess."""
    command = slider(hass, key)
    with pytest.raises(CommandError, match=f"Entity {command.entity_id} tells no present value"):
        changed(command, 1, State(command.entity_id, "on", {}), None)


async def test_what_is_no_step(hass: HomeAssistant) -> None:
    command = slider(hass, "brightness")
    state = State("light.desk", "on", {"brightness": 128})
    for bad in (0, True, "1", [1]):
        with pytest.raises(CommandError, match="by out of range"):
            changed(command, bad, state, None)


async def test_the_catalog_says_which(hass: HomeAssistant) -> None:
    """`by` only on sliders with a value to count from, and only for a Hub that knows it."""
    entities = [
        add(hass, "light.lamp", capabilities=light_modes("color_temp", "hs")),
        add(hass, "climate.ac", features=1, capabilities=dict(OFFER)),
    ]
    for value_by in (True, False):
        catalog = build(hass, *entities, light_color=True, value_by=value_by).to_json()
        told = {c["key"]: c.get("by") for d in catalog["devices"] for c in d["commands"]}
        assert {key for key, by in told.items() if by is not None} == (
            {"brightness", "color_temp", "temperature"} if value_by else set()
        )
        assert set(told.values()) <= {None, True}


async def test_quick_presses(
    hass: HomeAssistant,
    bridge_hub: FakeBridgeHub,
    lamp: er.RegistryEntry,  # noqa: F811
) -> None:
    """Each press counts from the one before, while the entity still shows the old value."""
    calls = async_mock_service(hass, "light", "turn_on")
    async_mock_service(hass, "light", "turn_off")
    hass.states.async_set("light.lamp", "on", {"brightness": 128})
    entry = await set_up(hass, bridge_hub, lamp)
    await acked(entry)
    now = [100.0]
    bridge(entry)._clock = lambda: now[0]

    async def press(command: str = "brightness", **kwargs: Any) -> int | None:
        assert (await bridge_hub.command(lamp.id, command, **kwargs))["ok"] is True
        return calls[-1].data.get("brightness_pct")

    assert [await press(by=10) for _ in range(3)] == [60, 70, 80]
    assert await press(by=-10) == 70
    # From a fixed value just sent, too
    assert await press(value=0.2) == 20
    assert await press(by=5) == 25
    # Another command came between, or time has passed: what the entity shows counts
    await press("off")
    assert await press(by=10) == 60
    now[0] += 3
    assert await press(by=10) == 60
    await hass.config_entries.async_unload(entry.entry_id)


async def test_quick_presses_of_two_sliders(hass: HomeAssistant, bridge_hub: FakeBridgeHub) -> None:
    """Each slider counts from its own last value, a volume in percent."""
    light = add(hass, "light.both", capabilities=light_modes("color_temp"), state="on")
    player = add(hass, "media_player.tv", features=MediaPlayerEntityFeature.VOLUME_SET, state="on")
    hass.states.async_set("light.both", "on", {"brightness": 128, "color_temp_kelvin": 3000})
    hass.states.async_set("media_player.tv", "playing", {"volume_level": 0.2})
    lights = async_mock_service(hass, "light", "turn_on")
    volumes = async_mock_service(hass, "media_player", "volume_set")
    entry = await set_up(hass, bridge_hub, light, player)
    await acked(entry)
    for _ in range(2):
        assert (await bridge_hub.command(light.id, "brightness", by=10))["ok"] is True
        assert (await bridge_hub.command(light.id, "color_temp", by=100))["ok"] is True
        assert (await bridge_hub.command(player.id, "volume", by=2))["ok"] is True
    assert [call.data.get("brightness_pct") for call in lights] == [60, None, 70, None]
    assert [call.data.get("color_temp_kelvin") for call in lights] == [None, 3100, None, 3200]
    assert [call.data["volume_level"] for call in volumes] == [0.22, 0.24]
    await hass.config_entries.async_unload(entry.entry_id)


async def test_switched_off_since(
    hass: HomeAssistant,
    bridge_hub: FakeBridgeHub,
    lamp: er.RegistryEntry,  # noqa: F811
) -> None:
    """A light switched off by hand right after a press stays off with "-"."""
    calls = async_mock_service(hass, "light", "turn_on")
    entry = await set_up(hass, bridge_hub, lamp)
    await acked(entry)

    async def press(by: int) -> int:
        assert (await bridge_hub.command(lamp.id, "brightness", by=by))["ok"] is True
        return calls[-1].data["brightness_pct"]

    # Off and still reported so: "+" adds up
    hass.states.async_set("light.lamp", "off", {"brightness": None})
    assert [await press(10) for _ in range(2)] == [10, 20]
    hass.states.async_set("light.lamp", "on", {"brightness": 51})
    assert await press(10) == 30
    hass.states.async_set("light.lamp", "off", {"brightness": None})
    assert await press(-10) == 0
    await hass.config_entries.async_unload(entry.entry_id)


async def test_a_cover_on_its_way(hass: HomeAssistant, bridge_hub: FakeBridgeHub) -> None:
    """A press counts from where the cover goes, not from where it is, until it stops."""
    cover = add(hass, "cover.blind", features=CoverEntityFeature.SET_POSITION, state="open")
    calls = async_mock_service(hass, "cover", "set_cover_position")
    entry = await set_up(hass, bridge_hub, cover)
    await acked(entry)
    now = [100.0]
    bridge(entry)._clock = lambda: now[0]

    async def press(by: int, state: str, position: int, *, since: float, wait: float = 0) -> int:
        """Press `wait` seconds after the last press, with the cover in `state` for `since`."""
        now[0] += wait
        hass.states.async_remove("cover.blind")
        hass.states.async_set(
            "cover.blind", state, {"current_position": position}, timestamp=time.time() - since
        )
        assert (await bridge_hub.command(cover.id, "position", by=by))["ok"] is True
        return calls[-1].data["position"]

    assert await press(30, "open", 20, since=60) == 50
    # It set off a second after that press
    assert await press(5, "opening", 36, since=4, wait=5) == 55
    # Already on its way when that was sent
    assert await press(-5, "opening", 48, since=8, wait=4) == 50
    # It stopped
    assert await press(10, "open", 49, since=1, wait=4) == 59
    # It set off again long after that press: somebody else sent it
    assert await press(10, "closing", 40, since=5, wait=15) == 50
    # Down, on its way to that 50
    assert await press(-5, "closing", 70, since=4, wait=5) == 45
    # Somebody else sent it on past that, down and then up
    assert await press(-5, "closing", 30, since=14, wait=10) == 25
    assert await press(30, "open", 25, since=60, wait=30) == 55
    assert await press(5, "opening", 70, since=11, wait=12) == 75
    await hass.config_entries.async_unload(entry.entry_id)


async def test_an_attribute_reported_between_two_presses(
    hass: HomeAssistant, bridge_hub: FakeBridgeHub
) -> None:
    """An entity that stays off and reports something else has not been switched off."""
    light = add(hass, "light.off", capabilities=light_modes("brightness"), state="off")
    heater = add(hass, "climate.off", features=1, capabilities=dict(OFFER), state="off")
    lights = async_mock_service(hass, "light", "turn_on")
    targets = async_mock_service(hass, "climate", "set_temperature")
    target = {"temperature": 21, "temperature_unit": "°C"}
    entry = await set_up(hass, bridge_hub, light, heater)
    await acked(entry)
    for turn in range(2):
        hass.states.async_set("light.off", "off", {"brightness": None, "turn": turn})
        hass.states.async_set("climate.off", "off", {**target, "current_temperature": 19 + turn})
        assert (await bridge_hub.command(light.id, "brightness", by=10))["ok"] is True
        assert (await bridge_hub.command(heater.id, "temperature", by=1))["ok"] is True
    assert [call.data["brightness_pct"] for call in lights] == [10, 20]
    assert [call.data["temperature"] for call in targets] == [22, 23]
    await hass.config_entries.async_unload(entry.entry_id)


async def test_a_fan_and_a_heater_switched_off_since(
    hass: HomeAssistant, bridge_hub: FakeBridgeHub
) -> None:
    """A fan that is off counts as 0; a thermostat that is off keeps its target."""
    fan = add(hass, "fan.on", features=FanEntityFeature.SET_SPEED, state="on")
    heater = add(hass, "climate.on", features=1, capabilities=dict(OFFER), state="heat")
    speeds = async_mock_service(hass, "fan", "set_percentage")
    targets = async_mock_service(hass, "climate", "set_temperature")
    entry = await set_up(hass, bridge_hub, fan, heater)
    await acked(entry)
    target = {"temperature": 21, "temperature_unit": "°C"}
    for fan_state, mode, by in (("on", "heat", 10), ("off", "off", -10)):
        hass.states.async_set("fan.on", fan_state, {"percentage": 50, "percentage_step": 1})
        hass.states.async_set("climate.on", mode, target)
        assert (await bridge_hub.command(fan.id, "speed", by=by))["ok"] is True
        assert (await bridge_hub.command(heater.id, "temperature", by=1))["ok"] is True
    assert [call.data["percentage"] for call in speeds] == [60, 0]
    assert [call.data["temperature"] for call in targets] == [22, 23]
    await hass.config_entries.async_unload(entry.entry_id)


async def test_a_failed_press_does_not_count(
    hass: HomeAssistant,
    bridge_hub: FakeBridgeHub,
    lamp: er.RegistryEntry,  # noqa: F811
) -> None:
    sent: list[int] = []
    fail = [True]

    async def fails(call: ServiceCall) -> None:
        sent.append(call.data["brightness_pct"])
        if fail:
            fail.clear()
            raise ValueError("bulb gone")

    hass.services.async_register("light", "turn_on", fails)
    hass.states.async_set("light.lamp", "on", {"brightness": 128})
    entry = await set_up(hass, bridge_hub, lamp)
    await acked(entry)
    assert (await bridge_hub.command(lamp.id, "brightness", by=10))["error"] == "bulb gone"
    assert (await bridge_hub.command(lamp.id, "brightness", by=10))["ok"] is True
    assert sent == [60, 60]
    # One that fails behind another takes only itself back
    sent.clear()
    sent.append(0)
    assert (await bridge_hub.command(lamp.id, "brightness", by=10))["ok"] is True
    fail.append(True)
    assert (await bridge_hub.command(lamp.id, "brightness", by=10))["ok"] is False
    assert (await bridge_hub.command(lamp.id, "brightness", by=10))["ok"] is True
    assert sent == [0, 70, 80, 80]
    refused = await bridge_hub.command(lamp.id, "toggle", by=10)
    assert refused["error"] == "the command cannot be changed by a step"
    await hass.config_entries.async_unload(entry.entry_id)


async def test_an_older_hub_is_not_told(
    hass: HomeAssistant,
    socket_enabled: None,
    lamp: er.RegistryEntry,  # noqa: F811
) -> None:
    """Without `ha_value_by` the catalog is as before."""
    hub = FakeBridgeHub(value_by=False)
    await hub.start()
    try:
        entry = await set_up(hass, hub, lamp)
        await acked(entry)
        assert not any("by" in command for command in hub.catalogs[0]["devices"][0]["commands"])
        await hass.config_entries.async_unload(entry.entry_id)
    finally:
        await hub.close()


async def test_presses_behind_a_slow_call(
    hass: HomeAssistant,
    bridge_hub: FakeBridgeHub,
    lamp: er.RegistryEntry,  # noqa: F811
) -> None:
    """A held key's ticks are dropped behind a slow light; a thermostat's presses all run."""
    heater = add(hass, "climate.heater", features=1, capabilities=dict(OFFER), state="heat")
    hass.states.async_set("climate.heater", "heat", {"temperature": 21, "temperature_unit": "°C"})
    hass.states.async_set("light.lamp", "on", {"brightness": 128})
    release = asyncio.Event()
    sent: list[float] = []
    now = [100.0]

    async def slow(call: ServiceCall) -> None:
        sent.append(call.data.get("temperature") or call.data["brightness_pct"])
        await release.wait()
        # Slower than the time a press counts from the one before
        now[0] += 4

    hass.services.async_register("light", "turn_on", slow)
    hass.services.async_register("climate", "set_temperature", slow)
    entry = await set_up(hass, bridge_hub, lamp, heater)
    await acked(entry)
    bridge(entry)._clock = lambda: now[0]
    for key, command, by, first, after in (
        (lamp.id, "brightness", 10, [60], [60]),
        (heater.id, "temperature", 1, [22], [22, 23, 24]),
    ):
        sent.clear()
        release.clear()
        presses = [asyncio.create_task(bridge_hub.command(key, command, by=by, wait=30))]
        await until(lambda first=first: sent == first)
        presses += [
            asyncio.create_task(bridge_hub.command(key, command, by=by, wait=30)) for _ in range(2)
        ]
        await asyncio.sleep(0.05)
        later(hass, 1.6)
        errors = [(await press)["error"] for press in presses]
        assert errors[0] == "still running"
        assert errors[1:] == (["device busy"] if key == lamp.id else ["still running"]) * 2
        release.set()
        await until(lambda after=after: sent == after)
        await hass.async_block_till_done()
        assert sent == after
    await hass.config_entries.async_unload(entry.entry_id)


class WholeCelsius(ClimateEntity):
    """A thermostat with whole Celsius degrees."""

    _attr_should_poll = False
    _attr_unique_id = _attr_name = "whole"
    _attr_native_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_supported_features = ClimateEntityFeature.TARGET_TEMPERATURE
    _attr_hvac_mode = HVACMode.HEAT
    _attr_min_temp = 16
    _attr_max_temp = 30
    _attr_target_temperature_step = 1
    _attr_native_target_temperature = 16

    def __init__(self) -> None:
        self._attr_hvac_modes = [HVACMode.OFF, HVACMode.HEAT]

    async def async_set_temperature(self, **kwargs: Any) -> None:
        self._attr_native_target_temperature = round(kwargs["temperature"])
        self.async_write_ha_state()


async def test_whole_celsius_steps_in_fahrenheit(
    hass: HomeAssistant, bridge_hub: FakeBridgeHub
) -> None:
    """65 °F would go back to 18 °C, which is 64 again: each press must reach another one."""
    hass.config.units = US_CUSTOMARY_SYSTEM
    thermostat = WholeCelsius()
    setup_test_component_platform(hass, "climate", [thermostat])
    assert await async_setup_component(hass, "climate", {"climate": {"platform": "test"}})
    await hass.async_block_till_done()
    exported = er.async_get(hass).async_get(thermostat.entity_id)
    assert exported is not None
    entry = await set_up(hass, bridge_hub, exported)
    await acked(entry)
    now = [100.0]
    bridge(entry)._clock = lambda: now[0]
    for by, end in ((1, 30), (-1, 16)):
        while (before := thermostat.target_temperature) != end:
            now[0] += 10
            assert (await bridge_hub.command(exported.id, "temperature", by=by))["ok"] is True
            assert thermostat.target_temperature == before + by
    # A Hub without `ha_value_by`: the remote sends the value it shows plus one step
    command = bridge(entry).catalog.device(exported.id).command("temperature")
    low, high = command.range
    for by, end in ((1, 30), (-1, 16)):
        while (before := thermostat.target_temperature) != end:
            now[0] += 10
            shown = hass.states.get(thermostat.entity_id).attributes["temperature"]
            value = min(1.0, max(0.0, (shown + by * command.step - low) / (high - low)))
            assert (await bridge_hub.command(exported.id, "temperature", value=value))["ok"]
            assert thermostat.target_temperature == before + by
    await hass.config_entries.async_unload(entry.entry_id)
