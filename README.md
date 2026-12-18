# nikcontrol

Control a Nikon Z5 II from a Windows PC over USB: live view, focusing, focus stacking and picture taking. Use it from a window, or let an AI agent or script run it through a built-in **MCP server**.

![The window: live view with focus peaking on the left, controls on the right, and a focus stack in progress](docs/images/window.jpg)

It was built for long, unattended jobs with many focus stacks, so it puts two things first:
- **Repeatable focus.** Every stack starts from the lens's own end stop, so errors don't build up from one stack to the next.
- **Surviving crashes.** Nikon's SDK sometimes crashes. The app restarts it, restores your settings and carries on, usually in about 10 seconds.

| If you want to... | Go to |
|---|---|
| Set it up | [Quick start](#quick-start) |
| Use the window | [The window](#the-window) |
| Connect an AI agent or a script | [The MCP server](#the-mcp-server) |
| Understand focus stacking | [How focus stacking works](#how-focus-stacking-works) |
| Build something on Nikon's SDK | [Nikon SDK problems and workarounds](#nikon-sdk-problems-and-workarounds) |
| Use it **as an agent** | [AGENTS.md](AGENTS.md): setup, connecting, and the operating guide |

> **Status:** working and tested on one setup: a Z5 II with firmware 1.20 and an AF-S Micro 60mm f/2.8G on an FTZ adapter, on Windows 11. Other Nikon cameras haven't been tried. See [what's missing](#whats-missing).

---

## Quick start

### What you need
- Windows 11 (64-bit) and a Nikon Z5 II on a USB cable.
- Python 3.12 or later. It was built and tested with 3.15.

Everything else is included: the camera program is already built, and Nikon's runtime files come with it.

### Set up
1. **Get this repository,** with `git clone` or **Code > Download ZIP**.
2. **Run the setup** in its folder:
   ```powershell
   powershell -ExecutionPolicy Bypass -File setup.ps1
   ```
3. **Prepare the camera.** Set it to **AF-S**, with the lens switch on **A** or **M/A**. The camera refuses focus commands in manual focus. Close other camera programs.
4. **Open the window:** double-click `start.cmd`.

It connects by itself and shows live view.

<details>
<summary>What the setup does, and how to do it by hand</summary>

| Step | By hand |
|---|---|
| Installs the Python packages into `.venv` | `python -m pip install -r requirements.txt` |
| Unpacks `bin\nikcam.zip` into `build`: the camera program, and the Nikon files it needs | Unzip it there yourself |
| Copies the SDK's three configuration files to the only folder the SDK reads them from, in your Windows profile. Existing ones are backed up, because other programs built on this SDK use them too. | `tools\install-sdk-config.ps1` |

**To build the camera program yourself,** you need the Nikon Remote SDK v2 [from Nikon](https://sdk.nikonimaging.com/apply/), unpacked so that `NikonSDKv2\Module\Win\HeaderFile` exists, and Visual Studio with the **Desktop development with C++** workload. Then run `setup.ps1 -Build`.

</details>

### Where pictures go
By default, to `Pictures\NikControl` in your user folder, in a subfolder for each day. To change that, create `.local\config.json`:

```json
{"pictures": "c:\\images"}
```

---

## The window

| To do this | Use |
|---|---|
| Focus somewhere | Click in the picture. The box turns green when it's in focus, red if it failed. |
| Aim without focusing | Right-click. When zoomed in, this also moves the view. |
| Zoom | `+` and `-`, or the buttons |
| See what's sharp | **Peaking** (`P`). Pick a colour, and set the sensitivity with the slider. |
| Turn the picture | `R` |
| Take a picture | **Take picture**. Files are numbered: `picture_001.nef`, `picture_002.nef`... |
| Take a focus stack | Click the nearest part and press **Set nearest**. Do the same with **Set farthest**. Choose a **Step**, then **Start stack**. |

The box lands on the nearest of the camera's fixed focus points, so it can be slightly off your click. Autofocus needs visible detail: it can't focus on a smooth, evenly lit surface.

You can close the window while a stack is running. The stack carries on.

---

## The MCP server

[MCP](https://modelcontextprotocol.io) lets AI agents use tools. This server gives them the camera: they can look through it, focus, change settings, take pictures and stacks, and check the results. The window and the agents share one camera service, so you can watch while an agent works.

### Start it
Opening the window starts it. To run it without a window:

```powershell
.\start.cmd -headless
```

To stop it, press Ctrl+C there.

| | |
|---|---|
| Address | `http://127.0.0.1:50510/mcp` (streamable HTTP) |
| Access | Programs on this computer only. Requests from web pages are refused. There's no password or token. |
| Port | Set the environment variable `NIKCONTROL_PORT` to use another one |
| Log | `.local\logs\server.log` |

### Connect a client

**The easy way:** open an agent such as Claude Code in this folder and say *"Use this"*. [AGENTS.md](AGENTS.md) tells it what to do.

**Claude Code, in this folder:** nothing more to do. It reads [.mcp.json](.mcp.json) and asks for your approval.

**Claude Code, in other projects:** copy `.mcp.json` there, or add its contents to an existing one:

```json
{
  "mcpServers": {
    "nikon": { "type": "http", "url": "http://127.0.0.1:50510/mcp" }
  }
}
```

**Other clients:** any MCP client that supports streamable HTTP. Give it the address above.

### Tools

| Tool | What it does |
|---|---|
| **Connection** | |
| `get_state` | Camera, lens, battery, main settings, running jobs |
| `connect`, `disconnect` | Take or release the camera |
| `restart_camera` | Restart the camera program and restore its settings |
| **Live view** | |
| `get_live_view_image` | The current picture, optionally with peaking |
| `start_live_view`, `stop_live_view` | Turn live view on or off |
| `zoom` | Zoom in on a point, or back out |
| **Focus** | |
| `autofocus_at` | Autofocus at a point |
| `find_focus` | Measure the focus position of a point, for planning a stack |
| `home_focus`, `move_focus` | Go to the near end stop, or move by a number of steps |
| **Settings** | |
| `get_settings`, `set_settings` | Shutter, aperture, ISO, white balance, file format and more, with the choices allowed right now |
| `save_profile`, `apply_profile` | Save and reuse a set of settings |
| `camera_setting` | Any other setting the camera offers |
| **Pictures** | |
| `capture` | Take one picture |
| `run_focus_stack` | Take a focus stack |
| `get_job`, `cancel_job` | Follow or stop a stack |
| **Checking** | |
| `get_preview` | Show a saved picture, or part of it |
| `check_image` | Sharpness, resolution, and clipping from the raw data |
| `check_stack` | Which slice is sharpest at each point |
| `get_diagnostics` | Recent SDK failures, where their logs are, and whether the camera's memory could be cleared at the last connect |

### Example: a focus stack from start to finish

The numbers are from the real stack shown [further down](#how-focus-stacking-works), shortened.

```jsonc
// 1. Look. Points given to other tools are pixels in this picture.
get_live_view_image {}
  → <picture>  {"width": 1024, "height": 680, "shows": "the whole image", "brightness_percent": 31}

// 2. Measure the nearest and the farthest part of the subject.
find_focus {"x": 690, "y": 293}   → {"position": 4266, "camera_point": [4075, 1737]}
find_focus {"x": 909, "y": 293}   → {"position": 4295, "camera_point": [5369, 1737]}

// 3. Take the stack.
run_focus_stack {"near": 4266, "far": 4295, "step": 25, "folder": "run1", "name": "stack",
                 "number": true, "notes": {"stop": 1}}
  → {"job": "1", "state": "done", "done": 7, "total": 7, "result": {"start": 4216, "step": 25, "slices": 7, ...}}

// 4. Check that both ends are covered, using the camera_point values from step 2.
check_stack {"folder": "run1", "name": "stack_001", "points": [[4075, 1737], [5369, 1737]]}
  → {"points": [{"sharpest_slice": 3.56, "covered": true}, {"sharpest_slice": 6.27, "covered": true}]}
```

### How it behaves
- **Points** are pixels in the last picture from `get_live_view_image`, also when zoomed in. Pass `"units": "camera"` to use camera coordinates (6048 × 4032) instead.
- **One thing at a time.** While a stack is running, other camera actions fail with "the camera is busy". Looking at live view and reading the state still work.
- **Long stacks.** `run_focus_stack` waits up to `wait_s` seconds (50 by default), then returns a job number for `get_job`. The stack carries on even if the client disconnects.
- **Files are never overwritten.** With `"number": true`, the next free number is added to the name.
- **Notes** are saved next to the pictures as JSON. Use them for things the camera doesn't know, such as a slider position.
- **Errors** say what's wrong and, where possible, what would work. For example: `iso can't be 101 now. Choices: 100, 125, 160...`
- **If the SDK crashes,** actions that are safe to repeat are repeated automatically. Otherwise the error says the camera was restarted, and you can try again.

### The skill
[.claude/skills/nikon-camera/SKILL.md](.claude/skills/nikon-camera/SKILL.md) tells an agent how to use these tools well: the order of steps, how to choose a step size, how to spare the lens, and what to do when something fails. Claude Code loads it by itself in this folder. Copy `.claude/skills/nikon-camera` into another project, or into your personal skills folder, to use it there.

---

## How focus stacking works

Up close, only a thin layer of the subject is in focus. A focus stack takes a series of pictures, moving the focus a little each time, and software merges the sharp parts.

This is a sword blade, about 3 cm wide, with a 60 mm macro lens at f/5.6. No slice is sharp all the way across. The merged picture is:

![Seven slices of a blade, each sharp in a different place, and the merged result, sharp everywhere](docs/images/stack-slices.jpg)

The same three spots at full detail:

![Back edge, ridge and cutting edge in slice 4, slice 6 and the merged picture](docs/images/stack-detail.jpg)

<details>
<summary>The merged picture, larger</summary>

![The merged picture](docs/images/stack-merged.jpg)

</details>

*The pictures are brightened for the screen. The slices were taken with `run_focus_stack`, and merged with `tools/merge_stack.py`.*

### Why stacks drift, and how this avoids it

The SDK can't say where the lens is focused. It can only move the focus by a number of motor steps, and **each separate move ends about 2 steps short**. Go out in eight small moves and back in one large one, and the lens doesn't return to where it started. Repeat that for a hundred stacks, and the subject is no longer in any of them.

So every stack here starts from a place that can always be found again, the lens's near end stop:

```mermaid
flowchart LR
    A["1. Go to the<br/>near end stop"] --> B["2. Back off and<br/>touch it again"]
    B --> C["3. One long move out<br/>to the start"]
    C --> D["4. Take a picture"]
    D --> E["5. One step<br/>further out"]
    E --> D
```

- **Positions are counted from the end stop.** A focus position of 4266 means 4,266 steps out from it. Larger is farther away.
- **The stop is touched twice,** because the first touch depends on where the lens came from.
- **After that, the focus only moves outward,** so slack in the mechanism can't add up.
- **Nothing overlaps.** The picture must have arrived complete before the focus moves, and the lens must have stopped before the next picture.

### Planning a stack

`find_focus` measures the position of a point: it zooms in, steps through focus, and finds where the detail is sharpest. Measure the nearest and the farthest part of the subject, and the rest follows:

- **Start** = nearest position − spare slices × step
- **Slices** = enough to pass the farthest position, plus the spare slices

| Setting | Default | What to consider |
|---|---|---|
| `step` | 25 | The distance between slices. Smaller for a wide aperture, larger for a small one. Too large leaves soft bands between slices; too small only costs time and wear. At f/5.6 with a 60 mm macro lens, 15 to 25 works. |
| `extra` | 2 | Spare slices at each end. They cover the uncertainty described below. |
| `settle_ms` | 300 | The pause after each move, to let vibration die down. |

**To find a good step,** take one stack with a small step, such as 10, and run `check_stack`. Its `curve` shows how quickly sharpness falls off from slice to slice. Neighbouring slices should both still be fairly sharp.

### How precise it is

Measured with the 60 mm lens on the adapter:

| | Steps |
|---|---|
| Typical error in returning to the same focus, touching the stop twice | 9 |
| The same, touching it only once | 16 |
| Difference seen between `find_focus` and the stack that followed | up to about 45 |
| Shortfall of each separate move | about 2 |

That's why two spare slices are the default, and why `check_stack` exists. It reports `"covered": false` if the sharpest slice is the first or the last, because the real peak may lie outside the stack.

### Go easy on the lens

Every focus move wears the lens's motor a little. Measuring a point takes about 30 moves the first time and 12 after that. A stack takes 4 moves plus one per slice. So:
- Reuse measured positions for as long as the subject and camera haven't moved.
- Don't use a smaller step, or more slices, than the job needs.
- `get_state` reports `focus_moves_since_start`.

### What a stack leaves behind

```
run1\
  stack_001_f01.nef ... stack_001_f07.nef     the slices, nearest first
  stack_001.json                              positions, settings, timing, failures, your notes
  incomplete\                                 slices from stacks that were cancelled or interrupted
```

To merge one, use stacking software such as Helicon Focus or Zerene Stacker. The included example works on the camera's built-in previews:

```powershell
python tools\merge_stack.py c:\images\run1\stack_001.json
```

---

## When something goes wrong

| Problem | What to do |
|---|---|
| "no camera found" | Is it on, and connected by USB? Is another camera program open? |
| "could not focus" | Choose a spot with more visible detail, or add light. |
| Focus commands fail | Set the camera to AF-S, and the lens switch to A or M/A. |
| Live view is black | It shows the real exposure. Raise the ISO, open the aperture, or use a slower shutter speed. |
| "the camera process was restarted" | The SDK crashed, and the camera is already back. Try again. |
| "could not bring the camera back" | Switch the camera off and on, then connect again. |
| "the camera is busy" | Something is running. `get_job` shows what, and `cancel_job` stops it. |
| A connection is refused as "not allowed" | It came from a web page. Use a program on this computer, with the address `127.0.0.1`. |

Each SDK failure leaves a folder in `.local\failures` with our log, the SDK's log, the settings at the time and a memory dump. `python tools\read_crash.py <folder>` prints what happened, without a debugger.

**Before sharing a failure folder:** memory dumps can contain private data.

---

## Nikon SDK problems and workarounds

These come from building this app on **Remote SDK v2.2.0** with a Z5 II. They're observations, not Nikon's documentation, and other versions may differ.

### Crashes and hangs

| Problem | What this app does |
|---|---|
| **The SDK crashes at random.** It uses an object that has already been freed, on one of its own threads, usually while live view is on. Four times in the first 35 minutes of running time. Details: [Nikon SDK Crashes](Nikon%20SDK%20Crashes.md). | The SDK runs in a process of its own. After a crash it's replaced, and the settings, zoom and live view are restored. |
| **It can hang while closing.** Windows then can't end the process, and every new one hangs while starting. Switching the camera off and on doesn't help. | The process ends without running the SDK's cleanup. If one still gets stuck, its last threads are ended directly. Leftovers are cleared before connecting. |
| **A picture left in the camera's memory makes the SDK hang** right after it connects. That happens when a transfer never finished, for example because the SDK failed during it. It's reproducible: 5 of 5 tries. One such hang left the camera unable to deliver pictures until it was switched off and on. | Before every connect, it tells the camera to delete what it still holds. The SDK has no command for that on the Z5 II, so the camera program sends the camera's own (`0x90C3`) through Windows, without the SDK. 0 hangs in 7 tries. Details: [hang 3](Nikon%20SDK%20Crashes.md#hang-3-a-picture-left-in-the-cameras-memory-reproducible). |
| **After a crash, the camera is still in live view,** and the SDK refuses to start it again. | Any leftover live view is stopped first. |

### "Done" doesn't mean done

| Problem | What this app does |
|---|---|
| **A focus move is reported as done while the lens is still moving.** The next command then fails as busy, or a picture is taken in motion. | After each move, it asks the camera whether it's ready, and waits until it is. |
| **A changed setting takes a moment to take effect.** Reading it back too early gives the old value. | It reads the setting until the new value shows up, and reports an error if it doesn't. |
| **After zooming, the next few live view pictures are still the old ones.** | It waits for the first picture at the new zoom. |

### Focus

| Problem | What this app does |
|---|---|
| **There's no way to read the focus position.** | It counts steps from the near end stop. |
| **Each separate move falls about 2 steps short.** | It goes out to the start in one long move. |
| **Where the lens stops at the end depends on where it came from.** | It touches the stop twice. |
| **Focus commands don't work in manual focus.** | They need an AF mode, so pictures are taken without refocusing unless you ask for it. |

### Smaller surprises

| Problem | What this app does |
|---|---|
| Pictures may go only to the memory card, depending on the camera's state. | It sets "save to computer" every time it connects. |
| The event for a saved picture gives a file name without its folder. | Each picture is saved to a temporary folder of its own, checked, and only then given its final name. |
| With a macro lens, the list of f-numbers shifts as the focus changes, because the camera shows the effective aperture. | It restores the aperture by its value, not its place in the list. |
| Live view pictures arrive in a 700 KB buffer that is mostly padding. | It cuts them off at the end of the JPEG. |
| The focus box position isn't reported while zoomed in. | It shows no box, instead of a wrong one. |
| Some settings share a name, and JPEG sizes are described with another camera's resolution. | It picks the one that can be set, and shows only L, M or S. |
| The SDK writes its own log, tens of megabytes an hour, to `%LOCALAPPDATA%\Nikon\NXTether`. | Nothing yet: delete old ones yourself now and then. |

---

## How it's built

```mermaid
flowchart LR
    W["Window<br/><i>viewer.py</i>"] --> S
    M["MCP clients<br/>agents, scripts"] --> S
    S["Camera service<br/><i>server.py, service.py</i>"] --> C["Supervisor<br/><i>camera.py</i>"]
    C -->|restarts it<br/>when it fails| P["Camera process<br/><i>nikcam.cpp</i>"]
    P --> K["Nikon SDK"] --> Z["Z5 II"]
```

| File | What it's for |
|---|---|
| `camera/nikcam.cpp` | The only program that loads the SDK. It takes one command at a time, and logs every SDK call before and after it. With `mtp` as its first argument, it sends one raw command to the camera without loading the SDK. |
| `bin/nikcam.zip` | The same program, ready to run, with the Nikon files it needs. After changing the source, update it with `build.ps1 -Package`. |
| `nikcontrol/camera.py` | Runs that program, restarts it after a failure, and restores the camera's state |
| `nikcontrol/processes.py` | Ends a stuck camera process for certain |
| `nikcontrol/stack.py` | Focus stacking, and measuring focus positions |
| `nikcontrol/service.py` | Everything the app can do, one operation at a time |
| `nikcontrol/server.py` | The MCP server |
| `nikcontrol/viewer.py`, `peaking.py` | The window, and focus peaking that ignores noise |
| `nikcontrol/nef.py` | Checks that NEF files are complete, and extracts their previews |
| `tools/` | SDK configuration, crash reading, focus precision test, merging example |
| `tests/` | Tests that need no camera: `python -m unittest discover tests` |

**Why two languages?** The camera process is C++ because it can then use Nikon's headers directly when it's built, instead of repeating Nikon's data structures here. It also keeps crash dumps clean: they contain only the SDK and one small program. Everything else is Python, which is quicker to change. You don't need a compiler: the finished program is in `bin/nikcam.zip`. It isn't signed.

**Be careful with `tools/focus_test.py`.** It measures a lens's precision with hundreds of focus moves. Once per lens is enough.

### What's missing
- Continuing a stack after the PC restarts
- Exposure brackets
- Video, and more than one camera
- Merging stacks from raw data

The full list of goals is in [docs/requirements.md](docs/requirements.md).

## Licence

This project's own code is under the [MIT License](LICENSE). **That doesn't cover Nikon's files.** `bin/nikcam.zip` includes unchanged runtime files from the Nikon Remote SDK v2.2.0, which belong to Nikon Corporation and are covered by its SDK licence. See [NOTICE.md](NOTICE.md).

**For contributors:** don't commit the SDK's documents, headers or sample code, and don't copy text from them.

This is an independent project. It is not made or endorsed by Nikon.
