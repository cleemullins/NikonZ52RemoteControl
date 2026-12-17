---
name: nikon-camera
description: Operates a Nikon Z5 II through the nikcontrol MCP server (tools such as get_live_view_image, autofocus_at, find_focus, run_focus_stack, capture, set_settings). Use when asked to take pictures or focus stacks with the camera, look through it, focus it, change its exposure or file settings, or check the sharpness or clipping of pictures it took.
---

# Operating the camera

The tools come from the `nikon` MCP server of nikcontrol. If they're missing, the server isn't running or connected: run `.\start.cmd` in the nikcontrol folder to open the window and start the service, or `.\start.cmd -headless` for the service alone. Setup is in its AGENTS.md.

## Always
- **Start with `get_state`,** and call `connect` if it isn't connected.
- **Look before you act.** Call `get_live_view_image` and look at the picture. Give points as pixels in that picture. Get a new one after zooming, or when anything has moved.
- **Spare the lens.** Every focus move wears its motor. Measure a point once and reuse its position while the camera and subject stay put. Don't repeat stacks or measurements just to be sure.
- **Leave the camera as you found it.** Before changing settings for a test, use `save_profile`, and `apply_profile` afterwards.
- **Report what was really taken:** the folder, names, number of files, and any failures in the result.
- Moving other equipment, such as a slider or lights, isn't part of these tools. Follow the user's rules for it.

## One picture
1. Check the exposure in the live view picture. It shows the real exposure: black means underexposed, not broken.
2. `autofocus_at` a spot with visible detail. Check that `focused` is true.
3. `capture` with a `folder` and `name`, or `"number": true` for automatic numbering. It doesn't refocus unless `autofocus` is true.
4. `check_image`: `clipped_percent` should be close to 0, unless bright reflections are expected.

## A focus stack
1. `get_live_view_image`, and find the nearest and the farthest part of the subject that must be sharp.
2. `find_focus` on each. Keep both `position` and `camera_point`.
3. `run_focus_stack` with `near`, `far`, `step`, `folder` and `name`.
4. If it returns `"state": "running"`, call `get_job` until it's done. Don't start anything else meanwhile.
5. `check_stack` with the two `camera_point` values.
   - **Covered:** done.
   - **Not covered:** look at the `curve`. If it still rises at the first or last slice, extend the stack on that side by two slices or so and take it again, once.

**Choosing `step`:** 25 suits f/5.6 with a 60 mm macro lens. Go down to 10 to 15 for wider apertures, up for smaller ones. The right step leaves neighbouring slices both fairly sharp in the `curve`. A thicker subject needs more slices, not a larger step.

**Many stacks in a row** (a subject moved between stops, or several light levels):
- Use the same `near`, `far` and `step` for all of them. They start from the lens's end stop, so they match.
- Put the position or light level in `notes`.
- If the height of the subject changes along the way, measure again only where it does. Use `check_stack` now and then to notice it.

## Focus positions
- They count motor steps outward from the lens's near end stop: 0 is as near as the lens can focus, larger is farther away.
- They belong to one lens, and one distance between camera and subject. They can be off by a few dozen steps, so keep the two spare slices (`extra`).
- After `autofocus_at` or `move_focus` the position isn't known. Only `find_focus`, `home_focus` and stacks work with positions.

## Settings
- `get_settings` gives the choices allowed right now; use one of those. `set_settings` takes several at once: `{"shutter": "1/100", "aperture": "5.6", "iso": 100}`.
- `exposure_mode` and `focus_mode` can only be read. They're set on the camera, so ask the user.
- The defaults suit archiving: RAW, lossless, full frame. Don't switch to high efficiency RAW unless asked, because some software can't open it.
- With a macro lens, the available f-numbers shift with focus. That's normal.

## When something fails

| Message | What to do |
|---|---|
| "the camera process was restarted" | The Nikon SDK crashed, and the camera is already back. Repeat the call. |
| "could not bring the camera back" | Ask the user to switch the camera off and on, then `connect`. |
| "the camera is busy" | Something is running. Use `get_job`. Don't cancel someone else's job without asking. |
| "could not focus" | Choose a spot with more detail or light. Smooth, mirror-like areas can't be focused on. |
| "already exists" | Choose another name, or use `"number": true`. Nothing is ever overwritten. |
| Odd behaviour without an error | `restart_camera` once. Then `get_diagnostics`. |

A stack that the SDK interrupts is taken again by itself, and the result lists it under `failures`. That's not a problem. If failures keep coming, tell the user and give the folder from `get_diagnostics`.
