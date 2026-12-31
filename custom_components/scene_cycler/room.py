"""A room: its scenes, which one it's showing, and cycling between them."""

from __future__ import annotations

import asyncio
from collections.abc import Collection, Mapping
from datetime import datetime, timedelta
from typing import Any

from homeassistant.components.light import ATTR_TRANSITION
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    ATTR_ENTITY_ID,
    EVENT_STATE_CHANGED,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_ON,
)
from homeassistant.core import (
    CALLBACK_TYPE,
    Context,
    CoreState,
    Event,
    EventStateChangedData,
    HomeAssistant,
    callback,
)
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import (
    device_registry as dr,
    entity_registry as er,
    issue_registry as ir,
)
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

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
    DOMAIN,
    MANUAL,
    OFF,
    SCOPE_AREA,
    SETTLE,
    STORAGE_VERSION,
)
from .lights import (
    expand,
    group_members,
    read_targets,
    room_lights,
    scene_entities,
    scene_states,
)
from .matching import (
    OFF_TARGET,
    SWITCHABLE,
    Target,
    Tolerances,
    closest_scene,
    compared_domains,
    cycle_step,
    differences,
    domain_of,
    is_known,
    room_targets,
    score,
)
from .transit import Transit

LIGHT_DOMAIN = "light"
SCENE_DOMAIN = "scene"
EVENT_SCENE_RELOADED = "scene_reloaded"


class Room:
    """Tracks which scene a room is showing and applies scenes to it."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        options = entry.options
        # Whether the room is its area's lights, rather than what its scenes set.
        self.by_area = entry.data.get(CONF_ROOM_SCOPE, SCOPE_AREA) == SCOPE_AREA
        self.area_id: str | None = entry.data.get(CONF_AREA)
        self.scenes: list[str] = list(options[CONF_SCENES])
        self.off_scene: str | None = options.get(CONF_OFF_SCENE)
        self.include_off: bool = options[CONF_INCLUDE_OFF]
        self.wrap: bool = options[CONF_WRAP]
        self.follow_default: bool = options[CONF_FOLLOW_DEFAULT]
        self.excluded: list[str] = list(options[CONF_EXCLUDED_LIGHTS])
        self.step_from_closest: bool = options[CONF_STEP_FROM_CLOSEST]
        self.closest_threshold: float = options[CONF_CLOSEST_THRESHOLD]
        self.domains = compared_domains(
            switches=options[CONF_COMPARE_SWITCHES], covers=options[CONF_COMPARE_COVERS]
        )
        self.tolerances = Tolerances(
            brightness=options[CONF_BRIGHTNESS_TOLERANCE],
            position=options[CONF_POSITION_TOLERANCE],
        )
        self.default: str = options[CONF_DEFAULT_SCENE]

        # A scene entity id, OFF, MANUAL, or None until the lights are known.
        self.current: str | None = None
        # The last scene the room was showing, which MANUAL is compared against.
        self.last_scene: str | None = None
        # Entities that don't match last_scene while MANUAL.
        self.differences: list[str] = []
        # The entities that make up the room.
        self.tracked: set[str] = set()
        # How far the room is from each scene: 0 is a match, None is unknown.
        self.scores: dict[str, float | None] = {}

        self._store: Store[dict[str, Any]] = Store(
            hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}"
        )
        self._listeners: list[CALLBACK_TYPE] = []
        self._unsubs: list[CALLBACK_TYPE] = []
        self._watched: set[str] = set()
        self._hold_until: datetime | None = None
        # What the integration last applied, while anything's still on its way.
        self._transit: Transit | None = None
        self._cancel_evaluate: CALLBACK_TYPE | None = None

    # Lifecycle

    async def async_start(self) -> None:
        stored = await self._store.async_load() or {}
        # The default persists across restarts when an automation changes it,
        # unless it's since been changed in the room's options.
        if (
            stored.get("configured_default") == self.default
            and stored.get("default") in self.scenes
        ):
            self.default = stored["default"]
        await self._async_save()

        self._refresh_tracked()
        self._unsubs += [
            self.hass.bus.async_listen(
                EVENT_STATE_CHANGED, self._on_state_changed, self._is_watched
            ),
            self.hass.bus.async_listen(EVENT_SCENE_RELOADED, self._on_change),
            self.hass.bus.async_listen(
                er.EVENT_ENTITY_REGISTRY_UPDATED, self._on_change
            ),
            self.hass.bus.async_listen(
                dr.EVENT_DEVICE_REGISTRY_UPDATED, self._on_change
            ),
        ]
        # Runs straight away if Home Assistant is already up. Its remover is
        # safe to call after it's fired, unlike a bus listen_once's.
        self._unsubs.append(async_at_started(self.hass, self._on_started))

    @callback
    def async_stop(self) -> None:
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        if self._cancel_evaluate:
            self._cancel_evaluate()
            self._cancel_evaluate = None

    async def async_remove(self) -> None:
        await self._store.async_remove()
        ir.async_delete_issue(self.hass, DOMAIN, self._issue_id)

    @callback
    def async_add_listener(self, listener: CALLBACK_TYPE) -> CALLBACK_TYPE:
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener)

    # State

    @property
    def is_on(self) -> bool:
        """Whether the room is on, without waiting for it to settle.

        That's whether any of its lights are on. If the room is what its
        scenes set, those lights may be part of being off (a hall light the
        off scene leaves on), so it's whether the room isn't off.
        """
        if self.by_area:
            return self._any_on()
        if self._in_transit():
            return self._transit.applied != OFF
        return self._has_known_state() and not self._is_off()

    @property
    def closest(self) -> str | None:
        """The scene the room is nearest to, or None if it's not near any."""
        if self.current in self.scenes:
            return self.current
        return closest_scene(self.scores, self.last_scene, self.closest_threshold)

    def scene_name(self, scene_id: str) -> str:
        if (state := self.hass.states.get(scene_id)) is not None:
            return state.name
        return scene_id

    # Actions

    async def async_next(
        self, transition: float | None = None, context: Context | None = None
    ) -> None:
        await self._async_step(False, transition, context)

    async def async_previous(
        self, transition: float | None = None, context: Context | None = None
    ) -> None:
        await self._async_step(True, transition, context)

    async def async_apply_default(
        self, transition: float | None = None, context: Context | None = None
    ) -> None:
        await self.async_apply(self.default, transition, context)

    async def async_apply(
        self,
        scene: str,
        transition: float | None = None,
        context: Context | None = None,
    ) -> None:
        """Apply a scene, turning off any of the area's lights it doesn't set."""
        if scene not in self.scenes:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="scene_not_in_room",
                translation_placeholders={"scene": scene, "room": self.entry.title},
            )
        # Without the scene's targets there's no knowing which lights it
        # leaves unset, so just apply it.
        targets = read_targets(self.hass, scene, self.domains)
        unset = (
            sorted(self.tracked - targets.keys())
            if self.by_area and targets is not None
            else []
        )
        self.last_scene = scene
        self._show(scene, transition, self._targets(scene))
        data = _transition(transition)
        await asyncio.gather(
            self.hass.services.async_call(
                SCENE_DOMAIN,
                SERVICE_TURN_ON,
                {ATTR_ENTITY_ID: scene, **data},
                blocking=True,
                context=context,
            ),
            self._turn_off(unset, data, context),
        )

    async def async_turn_off(
        self, transition: float | None = None, context: Context | None = None
    ) -> None:
        """Apply the off scene, or turn off everything in the room if there isn't one."""
        switchable = [e for e in self.tracked if domain_of(e) in SWITCHABLE]
        self._show(
            OFF,
            transition,
            self._targets(self.off_scene)
            if self.off_scene
            else dict.fromkeys(switchable, OFF_TARGET),
        )
        data = _transition(transition)
        if self.off_scene:
            await self.hass.services.async_call(
                SCENE_DOMAIN,
                SERVICE_TURN_ON,
                {ATTR_ENTITY_ID: self.off_scene, **data},
                blocking=True,
                context=context,
            )
        else:
            await self._turn_off(switchable, data, context)

    async def async_set_default(
        self, scene: str, context: Context | None = None
    ) -> None:
        """Change the default, following it if the room is set to and showing the old one."""
        if scene not in self.scenes:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="scene_not_in_room",
                translation_placeholders={"scene": scene, "room": self.entry.title},
            )
        old = self.default
        if scene == old:
            return
        self.default = scene
        await self._async_save()
        self._notify()
        if self.follow_default and self.current == old:
            await self.async_apply(scene, context=context)

    async def _async_step(
        self, reverse: bool, transition: float | None, context: Context | None
    ) -> None:
        target = cycle_step(
            self.scenes,
            self.default,
            self._step_from(),
            self.include_off,
            reverse,
            self.wrap,
        )
        if target == OFF:
            await self.async_turn_off(transition, context)
        else:
            await self.async_apply(target, transition, context)

    def _step_from(self) -> str | None:
        """What a press of next/previous steps on from."""
        # Pressing again while a scene is still being set means "the one after
        # that", even if a light has been changed in the meantime.
        if self._in_transit():
            return self._transit.applied
        if self.step_from_closest and self.current == MANUAL:
            return self.closest or MANUAL
        return self.current

    async def _turn_off(
        self,
        entity_ids: Collection[str],
        data: dict[str, Any],
        context: Context | None,
    ) -> None:
        """Turn off entities with their own domains' actions. Only lights can fade."""
        by_domain: dict[str, list[str]] = {}
        for entity_id in sorted(entity_ids):
            by_domain.setdefault(domain_of(entity_id), []).append(entity_id)
        await asyncio.gather(
            *(
                self.hass.services.async_call(
                    domain,
                    SERVICE_TURN_OFF,
                    {ATTR_ENTITY_ID: ids, **(data if domain == LIGHT_DOMAIN else {})},
                    blocking=True,
                    context=context,
                )
                for domain, ids in by_domain.items()
            )
        )

    @callback
    def _show(
        self,
        current: str,
        transition: float | None,
        targets: Mapping[str, Target | None] | None,
    ) -> None:
        """Show what's just been applied, and follow the room on its way there."""
        self.current = current
        self.differences = []
        now = dt_util.utcnow()
        self._hold_until = now + SETTLE + timedelta(seconds=transition or 0)
        previous, self._transit = (
            self._transit,
            Transit(current, targets, now, transition),
        )
        self._transit.start(self.hass.states.get, self.tolerances, previous, now)
        self._schedule_evaluate(self._hold_until)
        self._notify()

    # Detecting changes

    @callback
    def _is_watched(self, event_data: EventStateChangedData) -> bool:
        return event_data["entity_id"] in self._watched

    @callback
    def _on_state_changed(self, event: Event[EventStateChangedData]) -> None:
        # Not left until things settle: a light can arrive and be changed
        # again before then.
        if self._transit is not None:
            self._transit.note(
                event.data["entity_id"], event.data["new_state"], self.tolerances
            )
        self._schedule_evaluate(dt_util.utcnow() + SETTLE)

    @callback
    def _on_started(self, hass: HomeAssistant) -> None:
        self._evaluate()

    @callback
    def _on_change(self, event: Event | None = None) -> None:
        """Registries or scenes changed: recompute the room's lights soon."""
        self._schedule_evaluate(dt_util.utcnow())

    @callback
    def _schedule_evaluate(self, when: datetime) -> None:
        if self._hold_until is not None and when < self._hold_until:
            when = self._hold_until
        if self._cancel_evaluate:
            self._cancel_evaluate()
        delay = max((when - dt_util.utcnow()).total_seconds(), 0)
        self._cancel_evaluate = async_call_later(self.hass, delay, self._evaluate)

    @callback
    def _evaluate(self, _now: datetime | None = None) -> None:
        self._cancel_evaluate = None
        self._hold_until = None
        self._refresh_tracked()
        self._check_scenes_readable()

        now = dt_util.utcnow()
        if not self._in_transit():
            self._transit = None
        transit = self._transit
        waiting = transit.waiting(self.hass.states.get, now) if transit else set()
        self._update_scores(waiting)

        if transit is not None:
            # Look again when the wait runs out, if nothing changes first.
            self._schedule_evaluate(transit.next_deadline(self.hass.states.get, now))
        if transit is not None and self._on_course(transit, waiting, now):
            self._set_current(transit.applied, [])
        elif self._has_known_state():
            self._set_current(*self._match(waiting))
        self._notify()

    def _set_current(self, current: str, differences: list[str]) -> None:
        self.current = current
        self.differences = differences
        if current not in (OFF, MANUAL):
            self.last_scene = current

    def _in_transit(self) -> bool:
        return self._transit is not None and self._transit.active(
            self.hass.states.get, dt_util.utcnow()
        )

    def _on_course(self, transit: Transit, waiting: set[str], now: datetime) -> bool:
        """Whether everything that isn't still on its way is where it should be."""
        if transit.waiting_for_room(now):
            return True  # no telling, so assume it is
        return not differences(
            transit.targets, self.hass.states.get, self.tolerances, waiting
        )

    def _update_scores(self, waiting: set[str]) -> None:
        self.scores = {
            scene: score(targets, self.hass.states.get, self.tolerances, waiting)
            if (targets := self._targets(scene)) is not None
            else None
            for scene in self.scenes
        }

    def _match(self, waiting: set[str]) -> tuple[str, list[str]]:
        """What the room is showing, and how it differs from the last scene if nothing."""
        if self.current in self.scenes and self._matches(self.current):
            return self.current, []
        if self._is_off():
            return OFF, []
        for scene in self.scenes:
            if self._matches(scene):
                return scene, []
        if (targets := self._targets(self.last_scene or self.default)) is None:
            return MANUAL, []
        return MANUAL, differences(
            targets, self.hass.states.get, self.tolerances, waiting
        )

    def _is_off(self) -> bool:
        """Whether the off scene matches, or everything in the room is off.

        When the room is what its scenes set, only the off scene counts if it
        has one: it says what off is, and that may include things being on.
        """
        if self.off_scene and self._matches(self.off_scene):
            return True
        if self.off_scene and not self.by_area:
            return False
        # A room of nothing but covers can't be off this way.
        return not self._any_on() and any(
            domain_of(e) in SWITCHABLE and is_known(self.hass.states.get(e))
            for e in self.tracked
        )

    def _any_on(self) -> bool:
        return any(
            (state := self.hass.states.get(entity_id)) is not None
            and state.state == STATE_ON
            for entity_id in self.tracked
        )

    def _has_known_state(self) -> bool:
        return any(is_known(self.hass.states.get(e)) for e in self.tracked)

    def _matches(self, scene: str) -> bool:
        """Whether the room matches a scene, going by at least one entity."""
        targets = self._targets(scene)
        return (
            targets is not None
            and score(targets, self.hass.states.get, self.tolerances) == 0
        )

    def _targets(self, scene: str) -> dict[str, Target | None] | None:
        """What the room should be for a scene, or None if it can't be read."""
        if (targets := read_targets(self.hass, scene, self.domains)) is None:
            return None
        if self.by_area:
            return room_targets(targets, self.tracked)
        return {e: target for e, target in targets.items() if e not in self.excluded}

    @callback
    def _refresh_tracked(self) -> None:
        if self.by_area:
            self.tracked = room_lights(self.hass, self.area_id, self.excluded)
        else:
            self.tracked = scene_entities(
                self.hass, self._all_scenes, self.domains
            ) - set(self.excluded)
        watched = set(self.tracked)
        for scene in self._all_scenes:
            if (states := scene_states(self.hass, scene)) is not None:
                watched |= set(states) | expand(self.hass, set(states))
        # Groups too, so membership changes are noticed.
        self._watched = watched | _groups_of(self.hass, watched)

    @property
    def _all_scenes(self) -> list[str]:
        return self.scenes + ([self.off_scene] if self.off_scene else [])

    @property
    def _issue_id(self) -> str:
        return f"unreadable_scenes_{self.entry.entry_id}"

    @callback
    def _check_scenes_readable(self) -> None:
        """Raise a repair issue if scenes can't be read once Home Assistant is up."""
        if self.hass.state is not CoreState.running:
            return
        unreadable = [s for s in self._all_scenes if scene_states(self.hass, s) is None]
        if not unreadable:
            ir.async_delete_issue(self.hass, DOMAIN, self._issue_id)
            return
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            self._issue_id,
            is_fixable=False,
            severity=ir.IssueSeverity.ERROR,
            translation_key="unreadable_scenes",
            translation_placeholders={
                "room": self.entry.title,
                "scenes": ", ".join(unreadable),
            },
        )

    async def _async_save(self) -> None:
        await self._store.async_save(
            {
                "default": self.default,
                "configured_default": self.entry.options[CONF_DEFAULT_SCENE],
            }
        )

    @callback
    def _notify(self) -> None:
        for listener in list(self._listeners):
            listener()


def _transition(transition: float | None) -> dict[str, Any]:
    return {} if transition is None else {ATTR_TRANSITION: transition}


def _groups_of(hass: HomeAssistant, entity_ids: set[str]) -> set[str]:
    return {
        state.entity_id
        for state in hass.states.async_all(LIGHT_DOMAIN)
        if set(group_members(hass, state.entity_id)) & entity_ids
    }
