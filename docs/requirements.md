# Requirements

The goals this project was planned from. Most are built; [the README](../README.md#whats-missing) lists what's missing.

## Scope

**In scope:** general control of one Nikon Z5 II, for any kind of photography.

**Out of scope:**
- Controlling other equipment, such as sliders, turntables or lights. Other programs can do that and call this app through MCP.
- Merging focus stacks or exposure brackets (apart from a simple example), stitching, and raw developing.
- Video recording.
- More than one camera at a time (a limit of the Nikon SDK).

## Requirements

### 1. Connection
- Connect and disconnect from the app and through MCP.
- Show the camera, lens, battery level and connection state.
- Detect a dropped connection and reconnect without restarting the app.
- After reconnecting, restore the active settings profile and check that it took effect.

### 2. Live view
- Start and stop live view from the app and through MCP.
- Show at least 10 frames per second at the largest live view size the camera offers.
- Always show the newest frame, and drop old ones instead of falling behind.
- Recover by itself if the frames stop arriving.
- Focus peaking with adjustable colour and sensitivity.
- Zoom in on part of the image. Live view has far less detail than a photo, so fine focus can only be judged zoomed in.
- Rotate the displayed image for a camera mounted sideways.

### 3. Autofocus at a point
- Click in the live view to run contrast autofocus there.
- Do the same through MCP by giving a point.
- Use one coordinate system for the live view image, clicks and MCP points. A point chosen from a returned image must be usable without conversion.
- Report whether focus succeeded.
- Taking a picture must never refocus the lens unless the caller asks for it.

### 4. Camera settings
- Read and set ISO, Auto ISO, aperture, shutter speed, white balance (including colour temperature) and the image format settings listed under [Image format](#5-image-format).
- List the values the camera accepts at that moment.
- Read every setting back after changing it, and report an error if it didn't take effect.
- Save and load named settings profiles.
- Optionally lock a profile: check it before each capture and in each saved file, and stop if something has changed.

### 5. Image format
Every picture is saved on the computer as the camera's original file, with no conversion.

| Setting | Default | Other choices |
|---|---|---|
| Quality | RAW (NEF) | JPEG, or RAW and JPEG together |
| RAW compression | Lossless | The camera's two high-efficiency modes |
| Image area | Full frame (FX), 6048 × 4032 | The camera's DX, 1:1 and 16:9 crops |
| JPEG size | Large | Medium or small |
| JPEG quality | Fine, best quality | The camera's other quality levels |
| Save to | Computer | Memory card, or both |

- All of these can be read and set through MCP, with the choices taken from the camera.
- JPEG size doesn't affect NEF files. A NEF always has the full resolution of the selected image area.
- Return an error when a setting can't be used with the current ones, instead of ignoring it.
- Warn before using high-efficiency RAW, because some raw software can't open it.

### 6. Capture and files
- Choose the folder and file name for each capture, in the app and through MCP.
- Support name templates with a counter, date, and stack or bracket position.
- Never overwrite an existing file.
- Give a file its final name only once it is completely saved.
- Keep the files of a failed or cancelled stack separate from complete ones.
- Report each file's format, resolution and size after saving it.
- Record the settings, focus position and any caller-supplied notes with each image.

### 7. Focus stacking
Available in the app and through MCP, with a start position, step size, number of slices and settling delay.

Every stack runs the same way, so that small errors can't build up from one stack to the next:

1. Drive the lens to its near end stop, and confirm that it got there.
2. Step away from the camera to the start position.
3. Capture each slice, always stepping in the same direction.

Also needed:
- Store focus positions as a number of steps from the near end stop.
- Find the position of a given image point by stepping through focus and measuring sharpness.
- Set a stack from its nearest and farthest points, as well as by entering numbers.
- After a stack, report whether the sharpest slices for those points fall inside it.
- Show progress, and allow cancelling between slices.

### 8. Repeatable series
- Repeat the same stack any number of times with the same focus positions, for example while the light level changes.
- Exposure brackets, alone or combined with a focus stack.

### 9. Image checks
- Measure clipping from the raw file, for the whole image or a chosen area.
- Measure sharpness in a chosen area.
- Return a JPEG preview of any capture.

### 10. Reliability
Assume that the Nikon SDK will sometimes crash or hang. One failure should cost seconds, not the whole job.

- Run unattended for several hours.
- Losing the app window must not stop a running capture or stack.
- Keep the computer awake while work is in progress.

**No overlapping camera work**
- Never let a capture, an image download and a focus move overlap. An accepted command is not a finished one, so wait for each step to be confirmed complete before starting the next:
  1. The picture is taken.
  2. Its file has arrived and is complete.
  3. The focus move has finished.
  4. The settling delay has passed.
  5. The next picture can start.
- Apply the same rule to autofocus and settings changes.
- Wait for the camera's own signals, with a time limit, instead of relying on fixed delays.
- The SDK fetches live view frames by itself while live view is on. If testing shows that this adds to the failures, pause live view where the camera allows it.

**Automatic recovery**
- Run the Nikon SDK in its own process, so that a crash can't take down the MCP server, the app window or a running job.
- Treat a command that takes too long as a failure: stop the process and start a new one.
- After a restart, in this order:
  1. Reconnect, and confirm that it is the same camera and lens.
  2. Restore every setting the app has set, read each one back, and stop if one doesn't match.
  3. Return the lens to its near end stop. The step count can't be trusted after a crash, even though the lens itself may not have moved.
  4. Turn live view back on if it was on.
  5. Carry on with the job.
- Save a job's progress as it runs, so that it can also continue after the whole app or computer restarts.
- If a focus stack was interrupted, shoot the whole stack again. Keep the incomplete one separate.
- If a single picture was interrupted, first check whether its file arrived complete, so it isn't lost or taken twice.
- Report each recovery to the caller, with what was repeated.
- Stop after a set number of failed attempts, and say what a person needs to do. A restart may not fix everything: the camera itself may need switching off and on, and controls set by a physical switch or dial can't be restored by software.

**Diagnostic logging**
- Log every SDK call with its start time, end time, thread, values and result, to the millisecond. Log the start before making the call, so that a crash shows what was in progress.
- Log every event and completion the SDK reports, in the order received.
- Log live view as a regular summary (frame rate, longest gap, errors), and keep details of the last few seconds in memory that survives a crash.
- Give each job, capture and command an ID that appears in all the logs.
- Write each entry straight away, so that a crash can't lose the last ones.
- When the camera process fails, save one diagnostic folder with:
  - a full memory dump
  - our log and the SDK's own log for the minutes before
  - the camera's settings and the job in progress
  - the app, SDK, Windows and camera firmware versions
- Limit the total size of logs and dumps. The SDK's own log can grow by hundreds of megabytes a day.
- Leave personal details out of the diagnostic folder where possible, so that it can be shared in a bug report.
