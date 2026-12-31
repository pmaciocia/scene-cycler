"""Config and options flow for Scene Cycler.

Adding a room asks what makes it up (its area's lights, or what its scenes set),
then for its scenes, then for the default (chosen from those scenes) and what to
leave out of the room. The options flow has the last two steps.
"""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.const import CONF_NAME, PERCENTAGE
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import area_registry as ar, selector
import voluptuous as vol

from .const import (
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
    DEFAULT_OPTIONS,
    DOMAIN,
    MINOR_VERSION,
    SCOPE_AREA,
    SCOPE_SCENES,
)
from .lights import area_lights, expand, scene_entities, suggested_excludes
from .matching import compared_domains

# Only scenes from the scene editor or scenes.yaml can be read for matching.
SCENE_SELECTOR = selector.EntitySelectorConfig(
    domain="scene", integration="homeassistant"
)

SCENES_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_SCENES): selector.EntitySelector(
            selector.EntitySelectorConfig(
                domain="scene", integration="homeassistant", multiple=True
            )
        ),
        vol.Optional(CONF_OFF_SCENE): selector.EntitySelector(SCENE_SELECTOR),
        vol.Required(CONF_INCLUDE_OFF): selector.BooleanSelector(),
        vol.Required(CONF_WRAP): selector.BooleanSelector(),
        vol.Required(CONF_FOLLOW_DEFAULT): selector.BooleanSelector(),
        vol.Required(CONF_STEP_FROM_CLOSEST): selector.BooleanSelector(),
        vol.Required(CONF_COMPARE_SWITCHES): selector.BooleanSelector(),
        vol.Required(CONF_COMPARE_COVERS): selector.BooleanSelector(),
    }
)

SCOPE_SELECTOR = selector.SelectSelector(
    selector.SelectSelectorConfig(
        options=[SCOPE_AREA, SCOPE_SCENES],
        translation_key=CONF_ROOM_SCOPE,
        mode=selector.SelectSelectorMode.LIST,
    )
)

TOLERANCE_SELECTOR = selector.NumberSelector(
    selector.NumberSelectorConfig(
        min=0,
        max=50,
        step=1,
        unit_of_measurement=PERCENTAGE,
        mode=selector.NumberSelectorMode.BOX,
    )
)


def _validate_scenes(user_input: dict[str, Any]) -> dict[str, str]:
    if not user_input.get(CONF_SCENES):
        return {CONF_SCENES: "no_scenes"}
    if user_input.get(CONF_OFF_SCENE) in user_input[CONF_SCENES]:
        return {CONF_OFF_SCENE: "off_scene_in_cycle"}
    return {}


def _room_entities(
    hass: HomeAssistant, area_id: str | None, options: dict[str, Any]
) -> set[str]:
    """What the room is made of before anything's left out of it."""
    if area_id is not None:
        return expand(hass, area_lights(hass, area_id))
    scenes = [*options[CONF_SCENES]]
    if off_scene := options.get(CONF_OFF_SCENE):
        scenes.append(off_scene)
    domains = compared_domains(
        switches=options[CONF_COMPARE_SWITCHES], covers=options[CONF_COMPARE_COVERS]
    )
    return scene_entities(hass, scenes, domains)


def _room_form(hass: HomeAssistant, area_id: str | None) -> dict[str, Any]:
    """The room step's id and description, which depend on what makes up the room."""
    if area_id is None:
        return {"step_id": "scenes_room"}
    area = ar.async_get(hass).async_get_area(area_id)
    return {
        "step_id": "room",
        "description_placeholders": {"area": area.name if area else area_id},
    }


def _room_schema(
    hass: HomeAssistant, options: dict[str, Any], entities: set[str]
) -> vol.Schema:
    schema = vol.Schema(
        {
            vol.Required(CONF_DEFAULT_SCENE): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=[
                        selector.SelectOptionDict(
                            value=scene, label=_scene_name(hass, scene)
                        )
                        for scene in options[CONF_SCENES]
                    ],
                    mode=selector.SelectSelectorMode.DROPDOWN,
                )
            ),
            vol.Optional(CONF_EXCLUDED_LIGHTS): selector.EntitySelector(
                selector.EntitySelectorConfig(
                    include_entities=sorted(entities),
                    multiple=True,
                )
            ),
            vol.Required(CONF_BRIGHTNESS_TOLERANCE): TOLERANCE_SELECTOR,
            vol.Required(CONF_CLOSEST_THRESHOLD): selector.NumberSelector(
                selector.NumberSelectorConfig(
                    min=0, max=1, step=0.05, mode=selector.NumberSelectorMode.SLIDER
                )
            ),
        }
    )
    if options[CONF_COMPARE_COVERS]:
        schema = schema.extend(
            {vol.Required(CONF_POSITION_TOLERANCE): TOLERANCE_SELECTOR}
        )
    return schema


def _scene_name(hass: HomeAssistant, scene: str) -> str:
    state = hass.states.get(scene)
    return state.name if state else scene


class SceneCyclerConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1
    MINOR_VERSION = MINOR_VERSION

    def __init__(self) -> None:
        self._data: dict[str, Any] = {}
        self._options: dict[str, Any] = {}

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            self._data = user_input
            return await self.async_step_scenes()

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_NAME): selector.TextSelector(),
                    vol.Required(CONF_ROOM_SCOPE, default=SCOPE_AREA): SCOPE_SELECTOR,
                }
            ),
        )

    async def async_step_scenes(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """The scenes, and the area if that's what makes up the room.

        There's one room per area. Rooms made of what their scenes set aren't
        tied to anything, so there can be any number, overlapping or not.
        """
        by_area = self._data[CONF_ROOM_SCOPE] == SCOPE_AREA
        errors: dict[str, str] = {}
        if user_input is not None:
            if by_area:
                await self.async_set_unique_id(user_input[CONF_AREA])
                self._abort_if_unique_id_configured()
            if not (errors := _validate_scenes(user_input)):
                self._options = {**user_input}
                if by_area:
                    self._data[CONF_AREA] = self._options.pop(CONF_AREA)
                return await self.async_step_room()

        schema = SCENES_SCHEMA
        if by_area:
            schema = vol.Schema(
                {vol.Required(CONF_AREA): selector.AreaSelector()}
            ).extend(schema.schema)
        return self.async_show_form(
            step_id="scenes",
            data_schema=self.add_suggested_values_to_schema(
                schema, user_input or DEFAULT_OPTIONS
            ),
            errors=errors,
        )

    async def async_step_room(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(
                title=self._data.pop(CONF_NAME),
                data=self._data,
                options={
                    **DEFAULT_OPTIONS,
                    **self._options,
                    CONF_EXCLUDED_LIGHTS: [],
                    **user_input,
                },
            )

        area_id = self._data.get(CONF_AREA)
        entities = _room_entities(self.hass, area_id, self._options)
        return self.async_show_form(
            **_room_form(self.hass, area_id),
            data_schema=self.add_suggested_values_to_schema(
                _room_schema(self.hass, self._options, entities),
                {
                    **DEFAULT_OPTIONS,
                    CONF_DEFAULT_SCENE: self._options[CONF_SCENES][0],
                    CONF_EXCLUDED_LIGHTS: suggested_excludes(self.hass, entities),
                },
            ),
        )

    async_step_scenes_room = async_step_room

    @staticmethod
    @callback
    def async_get_options_flow(config_entry) -> SceneCyclerOptionsFlow:
        return SceneCyclerOptionsFlow()


class SceneCyclerOptionsFlow(OptionsFlow):
    def __init__(self) -> None:
        self._options: dict[str, Any] = {}

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            if not (errors := _validate_scenes(user_input)):
                # Leaving the off scene empty clears it.
                self._options = {
                    k: v
                    for k, v in self.config_entry.options.items()
                    if k != CONF_OFF_SCENE
                } | user_input
                return await self.async_step_room()

        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(
                SCENES_SCHEMA, user_input or self.config_entry.options
            ),
            errors=errors,
        )

    async def async_step_room(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(
                data={**self._options, CONF_EXCLUDED_LIGHTS: [], **user_input}
            )

        scenes = self._options[CONF_SCENES]
        default = self._options.get(CONF_DEFAULT_SCENE)
        area_id = self.config_entry.data.get(CONF_AREA)
        entities = _room_entities(self.hass, area_id, self._options)
        return self.async_show_form(
            **_room_form(self.hass, area_id),
            data_schema=self.add_suggested_values_to_schema(
                _room_schema(self.hass, self._options, entities),
                {
                    **self._options,
                    CONF_DEFAULT_SCENE: default if default in scenes else scenes[0],
                },
            ),
        )

    async_step_scenes_room = async_step_room
