"""Constants for Scene Cycler."""

from __future__ import annotations

from datetime import timedelta
from typing import Final

DOMAIN = "scene_cycler"

# Bumped whenever an option is added, so async_migrate_entry fills it in.
MINOR_VERSION = 2

CONF_AREA = "area"
# What makes up the room. In the entry's data rather than its options, because
# it's fixed at setup: it decides whether the entry has an area at all.
CONF_ROOM_SCOPE = "room_scope"
SCOPE_AREA = "area"  # the area's lights; the default, and all older entries
SCOPE_SCENES = "scenes"  # whatever the scenes set
CONF_SCENES = "scenes"
CONF_DEFAULT_SCENE = "default_scene"
CONF_OFF_SCENE = "off_scene"
CONF_INCLUDE_OFF = "include_off"
CONF_WRAP = "wrap"
CONF_FOLLOW_DEFAULT = "follow_default"
CONF_STEP_FROM_CLOSEST = "step_from_closest"
CONF_COMPARE_SWITCHES = "compare_switches"
CONF_COMPARE_COVERS = "compare_covers"
CONF_EXCLUDED_LIGHTS = "excluded_lights"
CONF_BRIGHTNESS_TOLERANCE = "brightness_tolerance"
CONF_POSITION_TOLERANCE = "position_tolerance"
CONF_CLOSEST_THRESHOLD = "closest_threshold"

DEFAULT_OPTIONS = {
    CONF_INCLUDE_OFF: False,
    CONF_WRAP: True,
    CONF_FOLLOW_DEFAULT: False,
    CONF_STEP_FROM_CLOSEST: False,
    CONF_COMPARE_SWITCHES: False,
    CONF_COMPARE_COVERS: False,
    CONF_EXCLUDED_LIGHTS: [],
    CONF_BRIGHTNESS_TOLERANCE: 5,  # % of full brightness
    CONF_POSITION_TOLERANCE: 5,  # % of a cover's travel or tilt
    # The worst score a scene can have and still be the closest one. 0 is a
    # match, 1 is everything wrong.
    CONF_CLOSEST_THRESHOLD: 0.5,
}

# What the room is showing when it isn't showing one of its scenes.
OFF: Final = "Off"
MANUAL: Final = "Manual"

# Lights report a change in several updates (Z2M sends one per attribute),
# so the room is only compared once they've been quiet this long. After the
# integration applies a scene, it also waits out the transition.
SETTLE = timedelta(seconds=2)

# Lights on a busy Zigbee network can take several seconds to follow a
# command. After the integration applies a scene, each light is waited for
# until it reaches its target or this long has passed (plus any transition),
# so slow lights don't make the room look like it's still on the previous
# scene and send the next press from the wrong place.
APPLY_TIMEOUT = timedelta(seconds=10)

# Shutters and blinds take far longer than a light to get there.
COVER_APPLY_TIMEOUT = timedelta(seconds=90)

# Light names ending in one of these words are usually indicators rather than
# room lighting ("Switch LED", "Button Backlight"), so they're pre-selected for
# exclusion when a room is set up. Only the last word counts: "LED Curtain" or
# "LED Strip" is lighting.
INDICATOR_WORDS = ("led", "backlight", "indicator")

STORAGE_VERSION = 1
