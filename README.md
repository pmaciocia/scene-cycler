# Scene Cycler

A Home Assistant custom integration for room lighting scenes. Each room has an ordered list of scenes and a default:

- A button can cycle through the scenes, turn the room on to its default, or turn it off.
- It notices when the lights are changed outside a scene, for example someone adjusting a bulb in its app, and shows the room as `Manual`.
- Automations can change the default (bright during the day, dimmer at night).

You add one entry per room. Each entry creates a device with:

| Entity | Shows / does |
|---|---|
| `select.<room>_scene` | The scene the room is showing, `Off` or `Manual`. Choosing a scene applies it; choosing `Off` turns the room off. Attributes: `scene_entity_id`, `closest_scene`, `scores` (see [below](#how-close-the-room-is-to-each-scene)) |
| `select.<room>_default_scene` | The default scene. Automations change it with `select.select_option` or `scene_cycler.set_default`. |
| `switch.<room>_lights` | On while any of the room's lights are on (for a room made of what its scenes set, while it isn't off). Turning it on applies the default (if the room is off); turning it off turns the room off. |
| `binary_sensor.<room>_modified` | On while the room is `Manual`. Attributes: `last_scene`, `differences` (what doesn't match it) |
| `button.<room>_next_scene`, `_previous_scene`, `_apply_default` | For dashboards |

## Actions

Each action targets a room's scene select, its device, or its area once the device is in one. All but `set_default` take an optional `transition` in seconds.

| Action | Does |
|---|---|
| `scene_cycler.next` / `previous` | Steps to the next or previous scene. From `Off` or `Manual`, applies the default, unless the room's options say otherwise. |
| `scene_cycler.apply_default` | Applies the default. |
| `scene_cycler.turn_off` | Applies the room's off scene, or turns off all its lights if it hasn't got one. |
| `scene_cycler.set_default` | Changes the default to `scene`, one of the room's scenes. |

```yaml
# A button: cycle on press, off on hold
- action: scene_cycler.next
  target:
    entity_id: select.living_room_scene
# Evening default at sunset
- action: scene_cycler.set_default
  target:
    entity_id: select.living_room_scene
  data:
    scene: scene.living_room_evening
```

## How it works

**What makes up the room** is chosen when you add it:

- *Its area's lights* (the usual choice): the lights in the room's area (set directly or through their device), with light groups expanded to their members. A scene fully describes the room: room lights it doesn't set are turned off when it's applied, and must be off for the room to count as showing it.
- *What its scenes set*: whatever its scenes and off scene list, in any area. Use it for something that isn't one area, such as a floor or a whole-house "calm mode". Applying a scene changes only what it lists, and only that has to match. The room is off when its off scene matches. Without an off scene, it's off when everything its scenes switch on or off is off, and turning it off turns those off but leaves covers where they are.

Either way, you can exclude entities. When you set the room up, those whose names end in LED, backlight or indicator (such as "Switch LED") are suggested.

**Scenes** are ordinary Home Assistant scenes made in the scene editor (or `scenes.yaml`). Scene Cycler reads what each one sets the lights to. If a light was unavailable when the scene was saved, applying the scene leaves that light alone, so it isn't turned off or compared.

**Cycling** goes through the list in order and wraps round. From `Off` or `Manual`, it starts at the default. With *Include off in the cycle*, off comes after a full lap, just before the default would come round again. For example, with scenes `[bright, evening, dimmed]` and default `evening`: evening → dimmed → bright → off → evening.

With *Wrap round* off, the list is a ladder for up and down buttons: next stops at the last scene and previous at the first. With off in the cycle, off is the bottom of the ladder: for `[dimmed, bright]`, next goes off → dimmed → bright and stays there, and previous goes back down to off. If off isn't in the cycle, a press while the room is off applies the default as usual.

**Detecting changes.** Whenever one of the room's lights changes, Scene Cycler waits for things to settle (2 s, plus any transition it started), then compares the lights to the scenes. It compares on/off and brightness, within the room's brightness tolerance (5% by default); colour isn't compared.

After it applies a scene itself, it shows that scene straight away and waits for each light to get there, for up to 10 s (plus any transition). Slow lights therefore don't make a press look like it didn't happen. Once a light has arrived it's compared as normal, so changing it shows up even while others are still on their way. A press while lights are still on their way steps on from the scene that was applied, so quick repeated presses go through the scenes in order.

- If the lights still match the scene the room was showing, nothing changes.
- If they all match another of the room's scenes, the room shows that one. So an automation that calls `scene.turn_on` directly keeps the room correct.
- If all the room's lights are off, or they match the off scene, the room shows `Off`.
- Otherwise it shows `Manual`. The next press of next or previous applies the default. With *Step on from the closest scene* on, it steps on from the scene the room is closest to instead, if one is within the room's *Closest scene threshold*.

Lights that are unavailable or unknown are left out of the comparison.

**Switches and covers** that a scene sets are always applied with it, but only compared if you turn that on for the room:

- *Compare switches*: switches and toggle helpers (`input_boolean`), for example for lights on a relay.
- *Compare covers*: position and tilt, within the room's position tolerance (5% by default), or open/closed if there's no position. Covers get 90 s to arrive rather than 10. One that stops short on the way counts as changed.

In a room made of its area's lights, these only affect which scene matches: the room still counts as off once its lights are off, and turning it off without an off scene only turns off lights. If a room is mostly relays, give it an off scene that turns them off, or make it a room of what its scenes set.

<a id="how-close-the-room-is-to-each-scene"></a>
**How close the room is to each scene.** The scene select's `scores` attribute has a number for each scene: 0 is a match, and 1 is everything wrong. It's the average over the room: anything on that should be off, or the reverse, counts as 1, and otherwise it's how far the brightness or position is outside the tolerance. `closest_scene` is the one with the lowest score, or `null` if they're all above the room's *Closest scene threshold* (0.5 by default). For example, to show "Evening (modified)" on a dashboard:

```yaml
{% set closest = state_attr('select.living_room_scene', 'closest_scene') %}
{% if is_state('select.living_room_scene', 'Manual') and closest %}
  {{ state_attr(closest, 'friendly_name') }} (modified)
{% else %}
  {{ states('select.living_room_scene') }}
{% endif %}
```

**Changing the default** with *Follow default changes* on: if the room is showing the old default, it switches to the new one straight away. With it off, or if the room is showing anything else, the new default takes effect the next time it's applied. A default changed by an automation persists across restarts. Choosing a different default in the room's options replaces it.

### Reading scenes

Home Assistant doesn't have a public API for what a scene sets. Scene Cycler reads it from the scene entities of Home Assistant's `homeassistant` scene platform. If a scene can't be read, because it was deleted or because a Home Assistant update changed how scenes are stored, the room raises a repair issue naming the scene. The room can still apply that scene, but it can't tell when the room is showing it.

## Install

### HACS

1. In HACS, open the menu → **Custom repositories**, add `https://github.com/pmaciocia/scene-cycler` with type **Integration**.
2. Download **Scene Cycler** and restart Home Assistant.

### Manually

Copy `custom_components/scene_cycler` into `/config/custom_components/` and restart Home Assistant.

### Set up

Go to **Settings → Devices & services → Add integration → Scene Cycler** and add each room. You can change scenes, the default, excluded lights and the other settings later with the room's **Configure** button. What makes up the room, and its area, are fixed; to change them, delete the room and add it again. Each area can have one room. Rooms made of what their scenes set don't have an area, and there can be any number of them, overlapping or not.

The room's device isn't put in its area, because Home Assistant would then repeat the area name in the entity IDs (`select.living_room_living_room_scene`). You can assign the area afterwards; the entity IDs won't change.

## Development

```sh
uv sync
uv run pytest
uv run ruff check custom_components tests
```

## Releasing

1. Bump `version` in `custom_components/scene_cycler/manifest.json` and `pyproject.toml`.
2. Add a `## <version>` section to `CHANGELOG.md` describing the changes for users.
3. Commit, then push a matching tag: `git tag -a v0.1.1 -m v0.1.1 && git push origin v0.1.1`.

The release workflow checks the tag matches the manifest, then creates the GitHub release that HACS installs from, with that version's changelog section as its notes.

## License

MIT
