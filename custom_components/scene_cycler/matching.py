"""Comparing a room to its scenes, and choosing the next scene in the cycle.

Kept free of Home Assistant objects beyond `State`, so it can be tested on its own.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass

from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import State, split_entity_id

from .const import OFF

LIGHT = "light"
COVER = "cover"
SWITCHES = frozenset({"switch", "input_boolean"})

# What can be turned off. Covers have no "off", so they're left where they are.
SWITCHABLE = SWITCHES | {LIGHT}

# "opening" and "closing" say where a cover will end up when they're in a
# scene, but not where one is now.
COVER_MOVING = frozenset({"opening", "closing"})
_ON_STATES = frozenset({STATE_ON, "open"})
_OFF_STATES = frozenset({STATE_OFF, "closed"})


@dataclass(frozen=True)
class Target:
    """What a scene wants one entity to be. Numbers are None when it doesn't say."""

    on: bool  # for a cover, open
    brightness: int | None = None  # 0-255
    position: int | None = None  # 0-100
    tilt: int | None = None  # 0-100


OFF_TARGET = Target(on=False)


@dataclass(frozen=True)
class Tolerances:
    """How far off a number can be and still match, in % of its range."""

    brightness: float = 5
    position: float = 5  # tilt too


def domain_of(entity_id: str) -> str:
    return split_entity_id(entity_id)[0]


def compared_domains(switches: bool, covers: bool) -> frozenset[str]:
    """The domains a room compares: always lights, the rest if it's opted in."""
    domains = {LIGHT}
    if switches:
        domains |= SWITCHES
    if covers:
        domains.add(COVER)
    return frozenset(domains)


def scene_targets(
    states: Mapping[str, State],
    members: Callable[[str], list[str]],
    domains: Collection[str] = (LIGHT,),
) -> dict[str, Target | None]:
    """Targets for each entity a scene sets in `domains`, with light groups expanded.

    A group's target applies to each of its members, unless the scene also
    sets that member itself.

    The target is None for an entity that was unavailable when the scene was
    saved. Home Assistant leaves it alone when applying the scene, so it
    mustn't be compared, or turned off for not being in the scene.
    """
    explicit: dict[str, Target | None] = {}
    from_groups: dict[str, Target | None] = {}
    for entity_id, state in states.items():
        if (domain := domain_of(entity_id)) not in domains:
            continue
        target = _target(domain, state)
        if domain == LIGHT and (group_members := members(entity_id)):
            for member in group_members:
                from_groups.setdefault(member, target)
        else:
            explicit[entity_id] = target
    return from_groups | explicit


def _target(domain: str, state: State) -> Target | None:
    attributes = state.attributes
    if domain == COVER:
        return _cover_target(state)
    if state.state == STATE_OFF:
        return OFF_TARGET
    if state.state != STATE_ON:
        return None
    if domain == LIGHT:
        if (brightness := attributes.get("brightness")) is not None:
            return Target(on=True, brightness=round(float(brightness)))
        if (pct := attributes.get("brightness_pct")) is not None:
            return Target(on=True, brightness=round(float(pct) * 255 / 100))
    return Target(on=True)


def _cover_target(state: State) -> Target | None:
    if state.state in _ON_STATES or state.state == "opening":
        is_open = True
    elif state.state in _OFF_STATES or state.state == "closing":
        is_open = False
    else:
        return None
    position = state.attributes.get("current_position")
    tilt = state.attributes.get("current_tilt_position")
    return Target(
        # The position is what's applied, so it wins over a stale open/closed.
        on=is_open if position is None else position > 0,
        position=None if position is None else round(float(position)),
        tilt=None if tilt is None else round(float(tilt)),
    )


def room_targets(
    targets: Mapping[str, Target | None], room_lights: Iterable[str]
) -> dict[str, Target | None]:
    """A scene's targets, with room lights it doesn't mention treated as off."""
    return {light: OFF_TARGET for light in room_lights} | dict(targets)


def is_known(state: State | None) -> bool:
    """Whether there's a state to compare.

    A bulb dropping off the network isn't someone changing the room, so
    entities that are missing, unavailable or unknown are left out.
    """
    return state is not None and state.state not in (STATE_UNAVAILABLE, STATE_UNKNOWN)


def distance(target: Target, state: State, tolerances: Tolerances) -> float:
    """How far an entity is from its target: 0 is a match, 1 is as wrong as it gets.

    Being on instead of off, or the reverse, is 1. Otherwise it's how far the
    worst of its numbers is outside the tolerance, as a fraction of the range.
    Numbers that the scene doesn't set or the entity doesn't report are ignored.
    """
    attributes = state.attributes
    position = attributes.get("current_position")
    if target.position is None or position is None:
        # Neither on nor off (a cover on the move) is wrong either way.
        if state.state not in (_ON_STATES if target.on else _OFF_STATES):
            return 1.0
        position = None

    numbers = [
        (target.position, position, 100, tolerances.position),
        (
            target.tilt,
            attributes.get("current_tilt_position"),
            100,
            tolerances.position,
        ),
    ]
    if target.on:
        numbers.append(
            (
                target.brightness,
                attributes.get("brightness"),
                255,
                tolerances.brightness,
            )
        )
    return max(
        max(abs(actual - wanted) - tolerance * full / 100, 0) / full
        if wanted is not None and actual is not None
        else 0.0
        for wanted, actual, full, tolerance in numbers
    )


def _distances(
    targets: Mapping[str, Target | None],
    get_state: Callable[[str], State | None],
    tolerances: Tolerances,
    skip: Collection[str],
) -> dict[str, float]:
    """Distance from its target of every entity that can be compared."""
    return {
        entity_id: distance(target, state, tolerances)
        for entity_id, target in targets.items()
        if target is not None
        and entity_id not in skip
        and is_known(state := get_state(entity_id))
    }


def differences(
    targets: Mapping[str, Target | None],
    get_state: Callable[[str], State | None],
    tolerances: Tolerances,
    skip: Collection[str] = (),
) -> list[str]:
    """Entities that don't match their target, leaving out those in `skip`."""
    found = _distances(targets, get_state, tolerances, skip)
    return sorted(entity_id for entity_id, value in found.items() if value > 0)


def score(
    targets: Mapping[str, Target | None],
    get_state: Callable[[str], State | None],
    tolerances: Tolerances,
    skip: Collection[str] = (),
) -> float | None:
    """How far a room is from a scene: the average distance of its entities.

    Only an exact match is 0, whatever the rounding. None if there's nothing
    to compare.
    """
    found = _distances(targets, get_state, tolerances, skip)
    if not found:
        return None
    average = sum(found.values()) / len(found)
    return max(round(average, 2), 0.01) if average > 0 else 0.0


def closest_scene(
    scores: Mapping[str, float | None], last_scene: str | None, limit: float
) -> str | None:
    """The best-scoring scene, if any is within the limit.

    A tie goes to the scene the room last showed, then to the first listed.
    """
    near = {s: value for s, value in scores.items() if value is not None}
    near = {s: value for s, value in near.items() if value <= limit}
    return min(near, key=lambda s: (near[s], s != last_scene), default=None)


def cycle_step(
    scenes: list[str],
    default: str,
    current: str | None,
    include_off: bool,
    reverse: bool = False,
    wrap: bool = True,
) -> str:
    """The scene (or OFF) a press of next/previous should go to.

    The cycle runs through the list in order, wrapping round. It starts from
    the default, so when off is part of the cycle it comes after a full lap:
    just before the default would come round again.

    Without wrapping, the list is a ladder for up/down buttons: a press at
    either end stays there, and off, if it's in the cycle, is the bottom rung.
    """
    if not wrap:
        rungs = [OFF, *scenes] if include_off else scenes
        if current not in rungs:
            return default
        index = rungs.index(current) + (-1 if reverse else 1)
        return rungs[min(max(index, 0), len(rungs) - 1)]

    if current not in scenes:
        # Off, Manual or not yet known. Going backwards from off with off in
        # the cycle continues the lap, which ends with the scene before the
        # default. Everything else starts again from the default.
        if current == OFF and include_off and reverse:
            return scenes[(scenes.index(default) - 1) % len(scenes)]
        return default

    if reverse:
        if include_off and current == default:
            return OFF
        return scenes[(scenes.index(current) - 1) % len(scenes)]

    following = scenes[(scenes.index(current) + 1) % len(scenes)]
    if include_off and following == default:
        return OFF
    return following
