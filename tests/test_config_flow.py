"""Config and options flow."""

from __future__ import annotations

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.scene_cycler.const import (
    CONF_AREA,
    CONF_BRIGHTNESS_TOLERANCE,
    CONF_CLOSEST_THRESHOLD,
    CONF_COMPARE_COVERS,
    CONF_COMPARE_SWITCHES,
    CONF_DEFAULT_SCENE,
    CONF_EXCLUDED_LIGHTS,
    CONF_FOLLOW_DEFAULT,
    CONF_INCLUDE_OFF,
    CONF_OFF_SCENE,
    CONF_POSITION_TOLERANCE,
    CONF_ROOM_SCOPE,
    CONF_SCENES,
    CONF_STEP_FROM_CLOSEST,
    CONF_WRAP,
    DOMAIN,
    MINOR_VERSION,
    SCOPE_AREA,
    SCOPE_SCENES,
)

from conftest import (
    BLIND,
    BRIGHT,
    EVENING,
    HALL,
    LAMP,
    LED,
    MOVIE,
    NIGHT,
    SLEEP,
    TV,
    setup_room,
)

SCENES_INPUT = {
    CONF_SCENES: [EVENING, BRIGHT],
    CONF_INCLUDE_OFF: False,
    CONF_WRAP: True,
    CONF_FOLLOW_DEFAULT: True,
    CONF_STEP_FROM_CLOSEST: False,
    CONF_COMPARE_SWITCHES: False,
    CONF_COMPARE_COVERS: False,
}


async def start_flow(hass: HomeAssistant, scope: str = SCOPE_AREA):
    """Get as far as choosing the scenes."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["step_id"] == "user"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"name": "Living Room", CONF_ROOM_SCOPE: scope}
    )
    assert result["step_id"] == "scenes"
    return result


def suggested(result, key: str):
    for field in result["data_schema"].schema:
        if field == key:
            return (field.description or {}).get("suggested_value")
    raise KeyError(key)


async def test_user_flow(hass: HomeAssistant, area: str) -> None:
    # Lighting with "LED" in its name, which isn't an indicator.
    curtain = er.async_get(hass).async_get_or_create(
        "light",
        "test",
        "curtain",
        suggested_object_id="led_curtain",
        original_name="LED Curtain",
    )
    er.async_get(hass).async_update_entity(curtain.entity_id, area_id=area)
    hass.states.async_set(curtain.entity_id, "off", {"friendly_name": "LED Curtain"})

    result = await start_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_AREA: area, CONF_OFF_SCENE: SLEEP, **SCENES_INPUT},
    )
    assert result["step_id"] == "room"
    # The indicator LED is suggested for exclusion, and the first scene as default.
    assert suggested(result, CONF_EXCLUDED_LIGHTS) == [LED]
    assert suggested(result, CONF_DEFAULT_SCENE) == EVENING

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            CONF_DEFAULT_SCENE: BRIGHT,
            CONF_EXCLUDED_LIGHTS: [LED],
            CONF_BRIGHTNESS_TOLERANCE: 5,
            CONF_CLOSEST_THRESHOLD: 0.3,
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Living Room"
    assert result["data"] == {CONF_AREA: area, CONF_ROOM_SCOPE: SCOPE_AREA}
    assert result["options"] == {
        **SCENES_INPUT,
        CONF_OFF_SCENE: SLEEP,
        CONF_DEFAULT_SCENE: BRIGHT,
        CONF_EXCLUDED_LIGHTS: [LED],
        CONF_BRIGHTNESS_TOLERANCE: 5,
        CONF_CLOSEST_THRESHOLD: 0.3,
        CONF_POSITION_TOLERANCE: 5,
    }
    await hass.async_block_till_done()
    assert hass.states.get("select.living_room_scene") is not None


async def test_off_scene_cannot_be_in_cycle(hass: HomeAssistant, area: str) -> None:
    result = await start_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            CONF_AREA: area,
            CONF_OFF_SCENE: BRIGHT,
            **SCENES_INPUT,
        },
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_OFF_SCENE: "off_scene_in_cycle"}


async def test_one_room_per_area(hass: HomeAssistant, area: str) -> None:
    await setup_room(hass, area)
    result = await start_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_AREA: area, **SCENES_INPUT}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_options_flow_clears_off_scene_and_excludes(
    hass: HomeAssistant, area: str
) -> None:
    entry = await setup_room(hass, area, **{CONF_OFF_SCENE: SLEEP})

    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert suggested(result, CONF_OFF_SCENE) == SLEEP
    # Leaving the off scene empty clears it.
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**SCENES_INPUT, CONF_SCENES: [NIGHT, EVENING]}
    )
    assert result["step_id"] == "room"
    # The old default isn't in the new list, so the first scene is suggested.
    assert suggested(result, CONF_DEFAULT_SCENE) == NIGHT

    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            CONF_DEFAULT_SCENE: EVENING,
            CONF_BRIGHTNESS_TOLERANCE: 10,
            CONF_CLOSEST_THRESHOLD: 0.5,
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert CONF_OFF_SCENE not in entry.options
    assert entry.options[CONF_EXCLUDED_LIGHTS] == []
    assert entry.options[CONF_SCENES] == [NIGHT, EVENING]
    await hass.async_block_till_done()
    assert hass.states.get("select.living_room_default_scene").state == "Evening"


async def test_room_made_of_its_scenes(hass: HomeAssistant, area: str) -> None:
    await setup_room(hass, area)  # doesn't get in the way
    result = await start_flow(hass, SCOPE_SCENES)
    assert CONF_AREA not in result["data_schema"].schema
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            **SCENES_INPUT,
            CONF_SCENES: [EVENING, MOVIE],
            CONF_COMPARE_SWITCHES: True,
            CONF_COMPARE_COVERS: True,
        },
    )
    assert result["step_id"] == "scenes_room"
    excludable = result["data_schema"].schema[CONF_EXCLUDED_LIGHTS]
    assert set(excludable.config["include_entities"]) == {BLIND, HALL, LAMP, TV}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            CONF_DEFAULT_SCENE: EVENING,
            CONF_BRIGHTNESS_TOLERANCE: 5,
            CONF_POSITION_TOLERANCE: 10,
            CONF_CLOSEST_THRESHOLD: 0.5,
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {CONF_ROOM_SCOPE: SCOPE_SCENES}
    assert result["options"][CONF_POSITION_TOLERANCE] == 10
    await hass.async_block_till_done()

    # Its options work without an area too.
    entry = result["result"]
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], SCENES_INPUT
    )
    assert result["step_id"] == "scenes_room"
    # Covers aren't compared any more, so there's no tolerance to set.
    assert CONF_POSITION_TOLERANCE not in result["data_schema"].schema
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            CONF_DEFAULT_SCENE: EVENING,
            CONF_BRIGHTNESS_TOLERANCE: 5,
            CONF_CLOSEST_THRESHOLD: 0.5,
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_entry_from_before_the_new_options(
    hass: HomeAssistant, area: str
) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Living Room",
        data={CONF_AREA: area},
        options={
            CONF_SCENES: [BRIGHT, EVENING],
            CONF_DEFAULT_SCENE: EVENING,
            CONF_INCLUDE_OFF: True,
            CONF_FOLLOW_DEFAULT: False,
            CONF_EXCLUDED_LIGHTS: [LED],
            CONF_BRIGHTNESS_TOLERANCE: 8,
        },
        unique_id=area,
        minor_version=1,
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.minor_version == MINOR_VERSION
    # What it had is kept, and what's new behaves as it did before.
    assert entry.options[CONF_BRIGHTNESS_TOLERANCE] == 8
    assert entry.options[CONF_INCLUDE_OFF] is True
    assert entry.options[CONF_WRAP] is True
    assert entry.options[CONF_CLOSEST_THRESHOLD] == 0.5
    assert entry.options[CONF_COMPARE_SWITCHES] is False
    assert entry.options[CONF_COMPARE_COVERS] is False
    assert hass.states.get("select.living_room_scene").state == "Off"
