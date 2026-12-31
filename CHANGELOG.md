# Changelog

## 0.2.0b1

A beta, for trying these changes before 0.2.0. HACS only offers it if you turn on pre-releases for Scene Cycler.

Thanks to [@pelson](https://github.com/pelson), who proposed all of these ([#1](https://github.com/pmaciocia/scene-cycler/issues/1)). Existing rooms keep their settings, and the new options are off unless you turn them on.

### Added

- **Up and down buttons.** Turn off the new *Wrap round* option and next stops at the last scene, and previous at the first (or at off, if it's in the cycle), instead of going round.
- **Rooms that aren't one area.** When adding a room, you can now make it *what its scenes set* rather than an area's lights: a floor, or a whole-house "calm mode" alongside the rooms you have. Its scenes change only what they list, and nothing else is turned off.
- **Switches and covers can count towards the scene.** With *Compare switches* or *Compare covers* on, the room shows `Manual` if a relay, toggle helper, shutter or blind that the scene sets is changed. Covers get 90 s to finish moving.
- **How close the room is to each scene.** The scene select has new `closest_scene` and `scores` attributes, so a dashboard can show "Evening (modified)". The *Closest scene threshold* option sets how different the room can be from a scene and still count as close to it.
- **Carrying on from a scene you've adjusted.** With *Step on from the closest scene* on, next and previous after a small change to the lights step on from the scene it's closest to, rather than going back to the default.

### Changed

- **Changes made just after a scene is applied show up sooner.** Scene Cycler used to ignore all of the room's lights until they'd all reached the scene, or for 10 s. It now waits for each light separately, so changing one that's already there shows as `Manual` within a couple of seconds.
- **A press while lights are still on their way always steps on from the scene that was applied.** That includes when the room has already gone to `Manual` because one of the lights was changed. Before, next from `Manual` always applied the default; it still does once the lights have arrived or the wait is over.
- **Adding a room has one more step**, which asks what makes up the room.

### Fixed

- **Scenes saved while a light was offline now work.** The light was treated as if the scene turned it off, so the room showed `Manual` whenever it was on. It's now left alone, as Home Assistant does.

## 0.1.3

### Fixed

- **Lights like "LED Curtain" are no longer suggested for exclusion.** When a room is set up, lights that look like indicators are pre-selected to leave out of the room. Any name containing "LED" counted, so an LED curtain or strip was pre-selected too. Now only names ending in LED, backlight or indicator count ("Switch LED", "Button Backlight").

## 0.1.2

### Fixed

- **Pressing next quickly no longer repeats or skips scenes when the lights are slow.** Scene Cycler compared the lights 2 s after applying a scene. Lights on a busy Zigbee network can take longer than that to respond, so the room went back to showing the previous scene and the next press stepped from there. For example, Desktop was applied twice instead of Desktop then Main. It now keeps showing the scene it applied until the lights match it, for up to 10 s. Lights that never follow still show as `Manual` (or whatever they match) once that time is up.

## 0.1.1

### Fixed

- **No more "Unable to remove unknown job listener" error when a room reloads.** A room set up while Home Assistant was starting logged this error the next time it was reloaded, for example after changing its options. It was harmless, but is now gone.

## 0.1.0

First release.

- One entry per room, with an ordered list of Home Assistant scenes, a default, an optional off scene, and excluded lights.
- Cycle through a room's scenes with `scene_cycler.next` / `previous`, optionally with off as part of the cycle.
- Detects when a room's lights are changed outside its scenes (on/off and brightness), showing it as `Manual`, and adopts another of its scenes when the lights match it.
- Default scene changeable by automations, optionally switching the room to the new default straight away.
- On/off switch per room: on applies the default, off turns the room off.
