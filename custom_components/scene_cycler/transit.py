"""Following entities on their way to what the room just applied.

Lights on a busy network take a while to follow a command, and shutters take
longer still. Each one is waited for until it's reached its target or run out
of time. After that it's compared like any other, so a light that's changed
once it's arrived is noticed even while others are still on their way.

Kept free of Home Assistant objects beyond `State`, so it can be tested on its own.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import datetime, timedelta

from homeassistant.core import State

from .const import APPLY_TIMEOUT, COVER_APPLY_TIMEOUT
from .matching import (
    COVER,
    COVER_MOVING,
    Target,
    Tolerances,
    distance,
    domain_of,
    is_known,
)

type GetState = Callable[[str], State | None]


class Transit:
    """The scene (or OFF) a room last applied, and what's yet to get there."""

    def __init__(
        self,
        applied: str,
        targets: Mapping[str, Target | None] | None,
        now: datetime,
        transition: float | None = None,
    ) -> None:
        """Start waiting. Targets are None if the scene couldn't be read.

        There's nothing to follow then, so the room as a whole is waited for.
        """
        self.applied = applied
        self.targets = {
            entity_id: target
            for entity_id, target in (targets or {}).items()
            if target is not None
        }
        fade = timedelta(seconds=transition or 0)
        self._deadlines = {
            entity_id: now
            + (COVER_APPLY_TIMEOUT if domain_of(entity_id) == COVER else APPLY_TIMEOUT)
            + fade
            for entity_id in self.targets
        }
        self._room_deadline = now + APPLY_TIMEOUT + fade if targets is None else None
        self._arrived: set[str] = set()
        self._seen_moving: set[str] = set()

    def start(
        self,
        get_state: GetState,
        tolerances: Tolerances,
        previous: Transit | None,
        now: datetime,
    ) -> None:
        """Count entities that are already at their target as arrived.

        They may never report a change. But one that was still following the
        previous command isn't really there: it's about to leave for that
        command's target, and only then come back.
        """
        if previous is not None and previous.waiting_for_room(now):
            return
        in_flight = previous.waiting(get_state, now) if previous is not None else set()
        for entity_id in self.targets.keys() - in_flight:
            self.note(entity_id, get_state(entity_id), tolerances)

    def note(self, entity_id: str, state: State | None, tolerances: Tolerances) -> None:
        """Take in an entity's new state. Once it's arrived, it stays arrived."""
        if (target := self.targets.get(entity_id)) is None or not is_known(state):
            return
        if state.state in COVER_MOVING:
            # Even if it's passing its target, it hasn't stopped there.
            self._seen_moving.add(entity_id)
        elif distance(target, state, tolerances) == 0:
            self._arrived.add(entity_id)

    def waiting_for_room(self, now: datetime) -> bool:
        """Whether to wait without knowing what for, as the scene can't be read."""
        return self._room_deadline is not None and now < self._room_deadline

    def waiting(self, get_state: GetState, now: datetime) -> set[str]:
        """Entities that are still on their way.

        Not ones that are unavailable, which can't arrive, or covers that
        moved and then stopped short, which won't.
        """
        return {
            entity_id
            for entity_id, deadline in self._deadlines.items()
            if entity_id not in self._arrived
            and now < deadline
            and is_known(state := get_state(entity_id))
            and (entity_id not in self._seen_moving or state.state in COVER_MOVING)
        }

    def active(self, get_state: GetState, now: datetime) -> bool:
        return self.waiting_for_room(now) or bool(self.waiting(get_state, now))

    def next_deadline(self, get_state: GetState, now: datetime) -> datetime | None:
        """When something will next stop being waited for if nothing changes."""
        if self.waiting_for_room(now):
            return self._room_deadline
        return min(
            (self._deadlines[e] for e in self.waiting(get_state, now)), default=None
        )
