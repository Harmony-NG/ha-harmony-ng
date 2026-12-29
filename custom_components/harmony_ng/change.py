"""A slider changed by a step from its present value: `by` of an `ha_command` (API.md 12.4).

The Hub sends the step in the slider's own unit: percent, or the unit of its range. The sum is
done here, because the state the Hub knows can be seconds old.
"""

from __future__ import annotations

from math import ceil
from typing import Any, Final

from homeassistant.components.climate import ClimateEntityCapabilityAttribute
from homeassistant.components.fan import FanEntityStateAttribute
from homeassistant.components.light import LightEntityStateAttribute
from homeassistant.components.media_player import MediaPlayerEntityStateAttribute
from homeassistant.const import ATTR_TEMPERATURE, STATE_OFF
from homeassistant.core import State

from .export import MIXED_WHITE, CommandError, ExportCommand, is_number
from .report import as_sent, state_entry

PERCENT: Final = (0, 100)


def _percent(state: State, attribute: str, full: float) -> float | None:
    """Return an attribute that is `full` at 100 % as a percentage, None when it is no number."""
    value = state.attributes.get(attribute)
    return value / full * 100 if is_number(value) else None


def _white(state: State) -> float | None:
    """Return the kelvin of a light's white, None while it is off or shows a colour."""
    kelvin = state.attributes.get(LightEntityStateAttribute.COLOR_TEMP_KELVIN)
    if is_number(kelvin):
        return kelvin
    # A white mixed from colours is told by the colour alone, to 10 kelvin
    part = state_entry("", state, light_color=True).get("color_temp")
    warmest, coldest = MIXED_WHITE
    return None if part is None else round(warmest + part * (coldest - warmest), -1)


def present(command: ExportCommand, state: State) -> float | None:
    """Return the slider's value now in its own unit, None when the entity tells none."""
    if command.unit is not None:
        degrees = state.attributes.get(ATTR_TEMPERATURE)
        return degrees if is_number(degrees) else None
    if command.range is not None:
        return _white(state)
    if state.domain in ("light", "fan") and state.state == STATE_OFF:
        # "+" switches it on, "-" leaves it off
        return 0
    if state.domain == "light":
        value = _percent(state, LightEntityStateAttribute.BRIGHTNESS, 255)
        return None if value is None else round(value)
    if state.domain == "fan":
        return _percent(state, FanEntityStateAttribute.PERCENTAGE, 100)
    if state.domain == "cover":
        return _percent(state, "current_position", 100)
    return _percent(state, MediaPlayerEntityStateAttribute.MEDIA_VOLUME_LEVEL, 1)


def changed(
    command: ExportCommand, by: Any, state: State, before: float | None, least: float = 0
) -> float:
    """Return the slider's new value in its own unit: `by` more than now, within its limits.

    Args:
        command: the slider.
        by: the step, negative for less.
        state: the entity's state.
        before: the value sent a moment ago, which the entity may not show yet; None counts
            from the state.
        least: the least step of a target the entity does not round back.

    Raises:
        CommandError: a command no step changes, no step, no present value to count from, or a
            value past the end of the range already, which the step would move the other way.
    """
    if not command.by:
        raise CommandError("the command cannot be changed by a step")
    if not is_number(by) or by == 0:
        raise CommandError("by out of range")
    now = present(command, state) if before is None else before
    if now is None:
        raise CommandError(f"Entity {command.entity_id} tells no present value")
    low, high = command.range or PERCENT
    speeds = (
        state.attributes.get(FanEntityStateAttribute.PERCENTAGE_STEP)
        if state.domain == "fan"
        else None
    )
    step = max(speeds, 1) if is_number(speeds) else max(command.step or 1, least)
    # Less than one step would change nothing
    steps = max(round(abs(by) / step), 1) * (1 if by > 0 else -1)
    if abs(steps * step) >= 1:
        # From the step the Hub was told: 21 °C on a thermostat in Fahrenheit is shown as 21.1. Half
        # a degree counts from what is shown: from 23, 73 °F, it would be 22.5, 73 °F again
        now = as_sent(
            now, state.attributes.get(ClimateEntityCapabilityAttribute.TARGET_TEMP_STEP), command
        )
    start, now = now, min(max(now, low), high)
    if is_number(speeds):
        # A fan with three speeds has 33, 66 and 100 %, each rounded down: the present speed is
        # the next one up from what it tells, and 67 would be the third already
        new: float = int((ceil(now / step - 1e-6) + steps) * step + 1e-6)
    else:
        new = now + steps * step
    new = min(max(new, low), high)
    new = command.within_limits(new, state) if command.unit is not None else round(new, 1)
    if (new - start) * by < 0:
        # A frost target below the range: "-" must not turn the heating up to its start
        raise CommandError(f"Entity {command.entity_id} is already past the end of its range")
    return new


def past_rounding(command: ExportCommand, asked: float, state: State, least: float) -> float:
    """Return a thermostat's asked target, or the next one the entity does not round back.

    A remote's "+" sends the target it shows plus one step. In Fahrenheit an entity with whole
    Celsius degrees rounds that back to where it was, so no press would ever move it.
    """
    now = present(command, state)
    if now is None or not 0 < abs(asked - now) < least:
        return asked
    return command.within_limits(now + (least if asked > now else -least), state)


def service_value(command: ExportCommand, value: float) -> float:
    """Return a value in the slider's unit as its service takes it."""
    if command.unit is not None:
        return value
    if command.range is not None or command.scale is not None:
        return round(value)
    return round(value / 100, 3)


def sent_value(command: ExportCommand, data: dict[str, Any]) -> float | None:
    """Return the value a service call of the slider sends, in its unit; None for any other."""
    if not command.by or command.value_field is None:
        return None
    value = data[command.value_field]
    return value * 100 if command.range is None and command.scale is None else value
