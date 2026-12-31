"""Rooms made of what their scenes set, with no area."""

from __future__ import annotations

from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant

from custom_components.scene_cycler.const import (
    CONF_COMPARE_COVERS,
    CONF_COMPARE_SWITCHES,
    CONF_DEFAULT_SCENE,
    CONF_EXCLUDED_LIGHTS,
    CONF_OFF_SCENE,
    CONF_SCENES,
    DOMAIN,
)

from conftest import (
    BLIND,
    CEILING,
    EVENING,
    HALL,
    LAMP,
    MOVIE,
    SLEEP,
    TV,
    settle,
    setup_room,
    setup_scenes_room,
)

SCENE = "select.living_room_scene"
SWITCH = "switch.living_room_lights"
EVERYTHING = {CONF_COMPARE_SWITCHES: True, CONF_COMPARE_COVERS: True}


async def call(hass: HomeAssistant, service: str) -> None:
    await hass.services.async_call(DOMAIN, service, {"entity_id": SCENE}, blocking=True)


async def test_is_made_of_what_the_scenes_set(hass: HomeAssistant, area: str) -> None:
    entry = await setup_scenes_room(hass, **EVERYTHING)
    assert entry.runtime_data.tracked == {LAMP, HALL, TV, BLIND}


async def test_switches_and_covers_are_opt_in(hass: HomeAssistant, area: str) -> None:
    entry = await setup_scenes_room(hass)
    assert entry.runtime_data.tracked == {LAMP, HALL}


async def test_scene_changes_and_compares_only_what_it_lists(
    hass: HomeAssistant, area: str, freezer: FrozenDateTimeFactory
) -> None:
    await setup_scenes_room(hass)
    hass.states.async_set(CEILING, "on", {"brightness": 255})
    hass.states.async_set(HALL, "on", {"brightness": 200})
    await call(hass, "apply_default")  # Evening: just the lamp
    await settle(hass, freezer)
    assert hass.states.get(CEILING).state == "on"
    assert hass.states.get(HALL).state == "on"
    assert hass.states.get(SCENE).state == "Evening"


async def test_turning_off_without_an_off_scene(
    hass: HomeAssistant, area: str, freezer: FrozenDateTimeFactory
) -> None:
    await setup_scenes_room(hass, **EVERYTHING)
    hass.states.async_set(CEILING, "on")  # in the area, but in none of the scenes
    await call(hass, "next")
    await call(hass, "next")  # Movie
    await settle(hass, freezer)
    assert hass.states.get(SCENE).state == "Movie"
    assert hass.states.get(SWITCH).state == "on"
    assert hass.states.get(TV).state == "on"

    await call(hass, "turn_off")
    assert {hass.states.get(e).state for e in (LAMP, HALL, TV)} == {"off"}
    assert hass.states.get(BLIND).state == "closed"  # left where it was
    assert hass.states.get(CEILING).state == "on"
    await settle(hass, freezer)
    assert hass.states.get(SCENE).state == "Off"
    assert hass.states.get(SWITCH).state == "off"


async def test_off_scene_decides_what_off_is(
    hass: HomeAssistant, area: str, freezer: FrozenDateTimeFactory
) -> None:
    await setup_scenes_room(hass, **{CONF_SCENES: [EVENING], CONF_OFF_SCENE: SLEEP})
    # Everything off isn't the off scene, which has the lamp on at 1.
    assert hass.states.get(SCENE).state == "Manual"

    await call(hass, "turn_off")
    assert hass.states.get(SWITCH).state == "off"  # straight away
    await settle(hass, freezer)
    assert hass.states.get(LAMP).state == "on"
    assert hass.states.get(SCENE).state == "Off"
    assert hass.states.get(SWITCH).state == "off"


async def test_excluded_entity_is_not_compared(
    hass: HomeAssistant, area: str, freezer: FrozenDateTimeFactory
) -> None:
    await setup_scenes_room(
        hass, **{CONF_DEFAULT_SCENE: MOVIE, CONF_EXCLUDED_LIGHTS: [HALL]}
    )
    await call(hass, "next")
    await settle(hass, freezer)
    hass.states.async_set(HALL, "off")
    await settle(hass, freezer)
    assert hass.states.get(SCENE).state == "Movie"


async def test_scene_with_nothing_available_doesnt_match(
    hass: HomeAssistant, area: str, freezer: FrozenDateTimeFactory
) -> None:
    await setup_scenes_room(hass)
    hass.states.async_set(HALL, "on", {"brightness": 200})
    hass.states.async_set(LAMP, "unavailable")  # all there is to Evening
    await settle(hass, freezer)
    assert hass.states.get(SCENE).state == "Manual"


async def test_alongside_an_area_room(
    hass: HomeAssistant, area: str, freezer: FrozenDateTimeFactory
) -> None:
    room = await setup_room(hass, area)
    house = await setup_scenes_room(hass)
    await house.runtime_data.async_apply(EVENING)
    await settle(hass, freezer)
    assert house.runtime_data.current == EVENING
    assert room.runtime_data.current == EVENING  # it noticed its lights change
