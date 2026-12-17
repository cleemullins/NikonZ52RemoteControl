# For agents

This repository controls a Nikon Z5 II camera over USB, on Windows, through an MCP server. If someone pointed you here and said "use this", they want you to operate the camera. Follow these steps.

## 1. Are the camera tools already there?
Look for MCP tools called `get_live_view_image`, `run_focus_stack` and `capture`, usually from a server called `nikon`.
- **Yes:** go to step 4.
- **No:** go on.

## 2. Set it up
Run this in the repository folder. It's safe to run again, and it says what it did:

```powershell
powershell -ExecutionPolicy Bypass -File setup.ps1
```

If it prints `SETUP STOPPED`, it also says what to do. One step needs a person: **downloading Nikon's SDK**, because Nikon's licence has to be accepted. Ask the user to do that, and don't look for the SDK elsewhere.

## 3. Start and connect
1. Start the service, and leave it running:
   - with a window the user can watch: `start.cmd`
   - without one: `start.cmd -headless`
2. Connect to it:
   - **Claude Code in this folder:** `.mcp.json` is already here. The user has to approve it and restart the session, so that the token set in step 2 is picked up.
   - **Claude Code in another project:** copy `.mcp.json` there. Copy `.claude/skills/nikon-camera` too.
   - **Anything else:** `http://127.0.0.1:50510/mcp`, streamable HTTP, with the header `Authorization: Bearer <token>`. The token is in the environment variable `NIKCONTROL_TOKEN`. Never print it, or write it into a file that gets committed.

## 4. Operate the camera
**Read [the skill](.claude/skills/nikon-camera/SKILL.md) first.** The essentials:
- Start with `get_state`, then `connect`, then `get_live_view_image`, and look at the picture.
- Points are pixels in the last picture you got.
- For a focus stack: `find_focus` on the nearest and farthest part, `run_focus_stack`, then `check_stack`.
- Focus moves wear the lens. Don't repeat them without a reason.
- If an error says the camera process was restarted, the Nikon SDK crashed and has recovered. Try again.

## If you're changing the code
- [README.md](README.md#how-its-built) explains the structure, how focus stacking works, and the SDK's problems with their workarounds. **Read the workarounds before changing anything in `camera/`, `camera.py` or `stack.py`:** most of the odd-looking code is one of them.
- Run `python -m unittest discover tests`. It needs no camera.
- After changing `camera/nikcam.cpp`, run `build.ps1 -Package` and commit `bin/nikcam.zip` with it. That needs Visual Studio with C++, and the SDK. A test fails if the two don't match.
- **Never commit** anything from `NikonSDKv2`, or text from its documents. Also never commit `.local`, which holds the token, logs and memory dumps.
- Test on the real camera sparingly, because of the lens. `tests/test_stack.py` has a simulated lens for focus logic.
- Add real SDK crashes to [Nikon SDK Crashes.md](Nikon%20SDK%20Crashes.md). The steps are at its end.
