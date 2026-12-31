"""Matching lights to scenes, and the cycle order."""

from __future__ import annotations

from homeassistant.core import State
import pytest

from custom_components.scene_cycler.const import OFF
from custom_components.scene_cycler.matching import (
    OFF_TARGET,
    Target,
    Tolerances,
    closest_scene,
    compared_domains,
    cycle_step,
    differences,
    distance,
    room_targets,
    scene_targets,
    score,
)

SCENES = ["bright", "evening", "dimmed"]


@pytest.mark.parametrize(
    ("current", "include_off", "reverse", "expected"),
    [
        # From a scene, step through the list and wrap round.
        ("bright", False, False, "evening"),
        ("dimmed", False, False, "bright"),
        ("bright", False, True, "dimmed"),
        # Off, Manual or unknown start from the default.
        (OFF, False, False, "evening"),
        ("Manual", False, False, "evening"),
        (None, False, True, "evening"),
        # With off in the cycle it comes after a full lap from the default
        # (evening): evening, dimmed, bright, off, evening.
        ("dimmed", True, False, "bright"),
        ("bright", True, False, OFF),
        (OFF, True, False, "evening"),
        # Backwards is the same lap in reverse.
        ("evening", True, True, OFF),
        (OFF, True, True, "bright"),
        ("bright", True, True, "dimmed"),
    ],
)
def test_cycle_step(current, include_off, reverse, expected) -> None:
    assert cycle_step(SCENES, "evening", current, include_off, reverse) == expected


@pytest.mark.parametrize(
    ("current", "include_off", "reverse", "expected"),
    [
        ("bright", False, False, "evening"),
        ("evening", False, True, "bright"),
        # The ends stay put.
        ("dimmed", False, False, "dimmed"),
        ("bright", False, True, "bright"),
        # Off in the cycle is the bottom rung.
        ("bright", True, True, OFF),
        (OFF, True, False, "bright"),
        (OFF, True, True, OFF),
        # Off outside the cycle isn't a rung, so either press applies the default.
        (OFF, False, False, "evening"),
        (OFF, False, True, "evening"),
        ("Manual", True, False, "evening"),
        (None, True, True, "evening"),
    ],
)
def test_cycle_step_without_wrapping(current, include_off, reverse, expected) -> None:
    assert (
        cycle_step(SCENES, "evening", current, include_off, reverse, wrap=False)
        == expected
    )


def test_cycle_step_single_scene() -> None:
    assert cycle_step(["only"], "only", "only", False) == "only"
    assert cycle_step(["only"], "only", "only", True) == OFF
    assert cycle_step(["only"], "only", OFF, True) == "only"


def test_scene_targets_expands_groups_and_skips_other_domains() -> None:
    states = {
        "light.group": State("light.group", "on", {"brightness": 100}),
        "light.a": State("light.a", "on", {"brightness": 50}),
        "light.c": State("light.c", "on", {"brightness_pct": 50}),
        "light.d": State("light.d", "on"),
        "light.e": State("light.e", "off", {"brightness": 100}),
        "input_select.old": State("input_select.old", "x"),
    }
    members = {"light.group": ["light.a", "light.b"]}
    targets = scene_targets(states, lambda e: members.get(e, []))

    assert targets == {
        "light.a": Target(True, 50),  # set itself, so the group's target doesn't apply
        "light.b": Target(True, 100),
        "light.c": Target(True, 128),
        "light.d": Target(True, None),
        "light.e": OFF_TARGET,
    }


def test_room_lights_not_in_scene_are_off() -> None:
    targets = room_targets({"light.a": Target(True, 10)}, ["light.a", "light.b"])
    assert targets == {"light.a": Target(True, 10), "light.b": OFF_TARGET}


def test_differences() -> None:
    states = {
        "light.within": State("light.within", "on", {"brightness": 110}),
        "light.outside": State("light.outside", "on", {"brightness": 120}),
        "light.should_be_off": State("light.should_be_off", "on"),
        "light.should_be_on": State("light.should_be_on", "off"),
        "light.any_brightness": State("light.any_brightness", "on", {"brightness": 3}),
        "light.unavailable": State("light.unavailable", "unavailable"),
    }
    targets = {
        "light.within": Target(True, 100),  # 10 off; 5% of 255 is 12.75
        "light.outside": Target(True, 100),
        "light.should_be_off": OFF_TARGET,
        "light.should_be_on": Target(True, 100),
        "light.any_brightness": Target(True, None),
        "light.unavailable": Target(True, 100),
        "light.missing": Target(True, 100),
    }
    assert differences(targets, states.get, Tolerances(brightness=5)) == [
        "light.outside",
        "light.should_be_off",
        "light.should_be_on",
    ]


def test_unavailable_when_saved_is_left_out() -> None:
    states = {
        "light.a": State("light.a", "unavailable"),
        "light.b": State("light.b", "unknown"),
        "light.c": State("light.c", "off"),
    }
    targets = scene_targets(states, lambda e: [])
    assert targets == {"light.a": None, "light.b": None, "light.c": OFF_TARGET}
    # Set, though not to anything, so it isn't a light the scene doesn't mention.
    assert room_targets(targets, ["light.a"])["light.a"] is None
    now = {"light.a": State("light.a", "on")}
    assert differences(targets, now.get, Tolerances()) == []


def test_only_the_rooms_domains_are_compared() -> None:
    states = {
        e: State(e, "on") for e in ("light.a", "switch.b", "input_boolean.c", "fan.d")
    } | {"cover.e": State("cover.e", "open")}

    def compared(**domains: bool) -> set[str]:
        return set(scene_targets(states, lambda e: [], compared_domains(**domains)))

    assert compared(switches=False, covers=False) == {"light.a"}
    assert compared(switches=True, covers=False) == {
        "light.a",
        "switch.b",
        "input_boolean.c",
    }
    assert compared(switches=False, covers=True) == {"light.a", "cover.e"}


def cover(state: str, position: int | None = None, tilt: int | None = None) -> State:
    return State(
        "cover.a", state, {"current_position": position, "current_tilt_position": tilt}
    )


@pytest.mark.parametrize(
    ("saved", "now", "matches"),
    [
        (cover("open", 50), cover("open", 54), True),
        (cover("open", 50), cover("open", 60), False),
        (cover("open", 50, 20), cover("open", 50, 80), False),
        (cover("closed", 0), cover("closed", 0), True),
        # 3% open is within tolerance of closed, whatever it calls itself.
        (cover("closed", 0), cover("open", 3), True),
        # Without a position to go by, it's open or closed.
        (cover("open"), cover("open", 40), True),
        (cover("closed"), cover("open", 40), False),
        (cover("open", 50), cover("closed"), False),
        (cover("open"), cover("opening"), False),
        # Saved on the move: where it was heading.
        (cover("closing"), cover("closed"), True),
    ],
)
def test_covers(saved: State, now: State, matches: bool) -> None:
    targets = scene_targets(
        {"cover.a": saved}, lambda e: [], compared_domains(switches=False, covers=True)
    )
    assert (distance(targets["cover.a"], now, Tolerances()) == 0) is matches


def test_score() -> None:
    targets = {
        "light.a": Target(True, 255),
        "light.b": OFF_TARGET,
        "light.gone": OFF_TARGET,
        "light.unset": None,
    }

    def scored(a: State, b: State, **kwargs) -> float | None:
        return score(
            targets,
            {"light.a": a, "light.b": b}.get,
            Tolerances(brightness=0),
            **kwargs,
        )

    full = State("light.a", "on", {"brightness": 255})
    nearly = State("light.a", "on", {"brightness": 254})
    off = State("light.b", "off")
    on = State("light.b", "on")
    assert scored(full, off) == 0
    assert scored(full, on) == 0.5  # half the lights are entirely wrong
    assert scored(full, on, skip={"light.b"}) == 0
    # Rounding doesn't turn a near miss into a match.
    assert scored(nearly, off) == 0.01
    assert score(targets, {}.get, Tolerances()) is None


def test_closest_scene() -> None:
    assert closest_scene({"a": 0.3, "b": 0.1, "c": None}, None, 0.5) == "b"
    assert closest_scene({"a": 0.6, "b": 0.7}, None, 0.5) is None
    assert closest_scene({"a": 0.2, "b": 0.2}, "b", 0.5) == "b"
    assert closest_scene({"a": 0.2, "b": 0.2}, None, 0.5) == "a"
    assert closest_scene({}, None, 0.5) is None
