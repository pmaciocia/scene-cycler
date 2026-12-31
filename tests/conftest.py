"""Shared fixtures: a living room with its lights, a helper, a blind and scenes."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.cover import CoverEntityFeature
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers import (
    area_registry as ar,
    config_validation as cv,
    device_registry as dr,
    entity_registry as er,
)
from homeassistant.setup import async_setup_component
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.scene_cycler.const import (
    CONF_AREA,
    CONF_DEFAULT_SCENE,
    CONF_ROOM_SCOPE,
    CONF_SCENES,
    DEFAULT_OPTIONS,
    DOMAIN,
    MINOR_VERSION,
    SCOPE_SCENES,
    SETTLE,
)

CEILING = "light.ceiling"
LAMP = "light.lamp"
LED = "light.switch_led"
HALL = "light.hall"  # not in the area
# Not a switch: setting up a room replaces the fake switch services with real ones.
TV = "input_boolean.tv"
BLIND = "cover.blind"

BRIGHT = "scene.bright"
EVENING = "scene.evening"
NIGHT = "scene.night"
SLEEP = "scene.sleep"  # off scene: everything off but the lamp at 1
STALE = "scene.stale"  # saved while the ceiling was unavailable
MOVIE = "scene.movie"  # the lamp and the hall, the TV helper on and the blind down


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


@pytest.fixture
def light_calls(hass: HomeAssistant) -> list[ServiceCall]:
    """Fake light services that set the light's state, like a real bulb would."""
    calls: list[ServiceCall] = []

    async def turn_on(call: ServiceCall) -> None:
        calls.append(call)
        for entity_id in cv.ensure_list(call.data[ATTR_ENTITY_ID]):
            hass.states.async_set(
                entity_id, "on", {"brightness": call.data.get("brightness", 255)}
            )

    async def turn_off(call: ServiceCall) -> None:
        calls.append(call)
        for entity_id in cv.ensure_list(call.data[ATTR_ENTITY_ID]):
            hass.states.async_set(entity_id, "off", {"brightness": None})

    hass.services.async_register("light", "turn_on", turn_on)
    hass.services.async_register("light", "turn_off", turn_off)

    async def switch(call: ServiceCall) -> None:
        for entity_id in cv.ensure_list(call.data[ATTR_ENTITY_ID]):
            hass.states.async_set(entity_id, call.service.removeprefix("turn_"))

    hass.services.async_register("input_boolean", "turn_on", switch)
    hass.services.async_register("input_boolean", "turn_off", switch)

    async def set_position(call: ServiceCall) -> None:
        for entity_id in cv.ensure_list(call.data[ATTR_ENTITY_ID]):
            set_cover(hass, call.data.get("position", 0), entity_id=entity_id)

    hass.services.async_register("cover", "set_cover_position", set_position)
    hass.services.async_register("cover", "close_cover", set_position)
    return calls


def set_cover(
    hass: HomeAssistant,
    position: int,
    state: str | None = None,
    entity_id: str = BLIND,
) -> None:
    hass.states.async_set(
        entity_id,
        state or ("open" if position else "closed"),
        {
            "current_position": position,
            "supported_features": CoverEntityFeature.OPEN
            | CoverEntityFeature.CLOSE
            | CoverEntityFeature.SET_POSITION,
        },
    )


@pytest.fixture
async def area(hass: HomeAssistant, light_calls) -> str:
    """The living room area, with its lights registered and off."""
    living_room = ar.async_get(hass).async_create("Living Room")
    entities = er.async_get(hass)
    for object_id in ("ceiling", "lamp"):
        entry = entities.async_get_or_create(
            "light", "test", object_id, suggested_object_id=object_id
        )
        entities.async_update_entity(entry.entity_id, area_id=living_room.id)

    # The LED is in the area through its device, like the UniFi switch LEDs.
    device_entry = MockConfigEntry(domain="test")
    device_entry.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=device_entry.entry_id, identifiers={("test", "switch")}
    )
    dr.async_get(hass).async_update_device(device.id, area_id=living_room.id)
    entities.async_get_or_create(
        "light",
        "test",
        "led",
        suggested_object_id="switch_led",
        device_id=device.id,
        original_name="LED",
    )

    for entity_id in (CEILING, LAMP, LED, HALL, TV):
        hass.states.async_set(entity_id, "off")
    set_cover(hass, 100)

    assert await async_setup_component(
        hass,
        "scene",
        {
            "scene": [
                {
                    "id": "bright",
                    "name": "Bright",
                    "entities": {
                        CEILING: {"state": "on", "brightness": 255},
                        LAMP: {"state": "on", "brightness": 200},
                    },
                },
                # The ceiling isn't set, so it should be off.
                {
                    "id": "evening",
                    "name": "Evening",
                    "entities": {LAMP: {"state": "on", "brightness": 80}},
                },
                {
                    "id": "night",
                    "name": "Night",
                    "entities": {LAMP: {"state": "on", "brightness": 10}},
                },
                {
                    "id": "sleep",
                    "name": "Sleep",
                    "entities": {
                        CEILING: "off",
                        LAMP: {"state": "on", "brightness": 1},
                    },
                },
                {
                    "id": "stale",
                    "name": "Stale",
                    "entities": {
                        CEILING: "unavailable",
                        LAMP: {"state": "on", "brightness": 120},
                    },
                },
                {
                    "id": "movie",
                    "name": "Movie",
                    "entities": {
                        LAMP: {"state": "on", "brightness": 30},
                        HALL: {"state": "on", "brightness": 60},
                        TV: "on",
                        BLIND: {"state": "closed", "current_position": 0},
                    },
                },
            ]
        },
    )
    await hass.async_block_till_done()
    return living_room.id


async def setup_room(
    hass: HomeAssistant, area_id: str, **options: Any
) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Living Room",
        data={CONF_AREA: area_id},
        options={
            **DEFAULT_OPTIONS,
            CONF_SCENES: [BRIGHT, EVENING, NIGHT],
            CONF_DEFAULT_SCENE: BRIGHT,
            "excluded_lights": [LED],
            **options,
        },
        unique_id=area_id,
        minor_version=MINOR_VERSION,
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def setup_scenes_room(hass: HomeAssistant, **options: Any) -> MockConfigEntry:
    """A room that's what its scenes set, with the same entity ids as setup_room's."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Living Room",
        data={CONF_ROOM_SCOPE: SCOPE_SCENES},
        options={
            **DEFAULT_OPTIONS,
            CONF_SCENES: [EVENING, MOVIE],
            CONF_DEFAULT_SCENE: EVENING,
            **options,
        },
        minor_version=MINOR_VERSION,
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def settle(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    """Let the room notice what the lights did."""
    freezer.tick(SETTLE + timedelta(seconds=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
