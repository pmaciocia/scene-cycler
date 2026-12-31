"""Following entities on their way to a scene."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from homeassistant.core import State

from custom_components.scene_cycler.matching import OFF_TARGET, Target, Tolerances
from custom_components.scene_cycler.transit import Transit

NOW = datetime(2026, 1, 1, 20, 0, tzinfo=UTC)
A = "light.a"
BLIND = "cover.a"
OFF_STATES = {A: State(A, "off")}


def after(seconds: float) -> datetime:
    return NOW + timedelta(seconds=seconds)


def test_waits_until_arrival_or_deadline() -> None:
    transit = Transit("scene.x", {A: Target(True, 100)}, NOW, transition=5)
    assert transit.waiting(OFF_STATES.get, after(14)) == {A}
    assert transit.next_deadline(OFF_STATES.get, NOW) == after(15)
    assert not transit.active(OFF_STATES.get, after(15))

    transit.note(A, State(A, "on", {"brightness": 60}), Tolerances())  # still fading
    assert transit.active(OFF_STATES.get, NOW)
    transit.note(A, State(A, "on", {"brightness": 100}), Tolerances())
    assert not transit.active(OFF_STATES.get, NOW)  # wherever it goes from there


def test_doesnt_wait_for_unavailable_or_unset() -> None:
    transit = Transit("scene.x", {A: OFF_TARGET, "light.unset": None}, NOW)
    states = {A: State(A, "unavailable"), "light.unset": State("light.unset", "on")}
    assert transit.waiting(states.get, NOW) == set()


def test_unreadable_scene_waits_for_the_room() -> None:
    transit = Transit("scene.x", None, NOW, transition=2)
    assert transit.active({}.get, after(11))
    assert transit.next_deadline({}.get, NOW) == after(12)
    assert not transit.active({}.get, after(12))


def test_already_there_counts_as_arrived() -> None:
    transit = Transit("scene.x", {A: OFF_TARGET}, NOW)
    transit.start(OFF_STATES.get, Tolerances(), None, NOW)
    assert not transit.active(OFF_STATES.get, NOW)


def test_not_already_there_if_still_following_the_last_command() -> None:
    """Off, told to turn on, then told to turn off before it's reacted to either."""
    first = Transit("scene.x", {A: Target(True)}, NOW)
    second = Transit("scene.y", {A: OFF_TARGET}, after(1))
    second.start(OFF_STATES.get, Tolerances(), first, after(1))
    assert second.waiting(OFF_STATES.get, after(1)) == {A}


def test_cover_has_longer_unless_it_stops_short() -> None:
    down = {BLIND: Target(False, position=0)}
    still = {BLIND: State(BLIND, "open", {"current_position": 50})}
    closing = {BLIND: State(BLIND, "closing", {"current_position": 50})}

    transit = Transit("scene.x", down, NOW)
    # Hasn't started, or doesn't report moving: give it the full time.
    assert transit.waiting(still.get, after(89)) == {BLIND}
    assert not transit.active(still.get, after(90))

    transit.note(BLIND, closing[BLIND], Tolerances())
    assert transit.waiting(closing.get, after(30)) == {BLIND}
    assert not transit.active(still.get, after(30))  # stopped by someone


def test_cover_passing_its_target_hasnt_arrived() -> None:
    transit = Transit("scene.x", {BLIND: Target(True, position=50)}, NOW)
    passing = {BLIND: State(BLIND, "closing", {"current_position": 50})}
    transit.note(BLIND, passing[BLIND], Tolerances())
    assert transit.waiting(passing.get, NOW) == {BLIND}
