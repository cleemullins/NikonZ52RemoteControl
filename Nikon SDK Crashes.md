# Nikon SDK crashes

A record of the crashes inside Nikon's Remote SDK that this project has run into, with the evidence for each. Crashes caused on purpose to test recovery are not listed.

## Summary

| | |
|---|---|
| Crashes so far | 4, on 2026-12-16 and 2026-12-17, plus three kinds of hang ([1](#hang-1-2026-12-17-0009), [2](#hang-2-2026-12-17-123937), [3](#hang-3-a-picture-left-in-the-cameras-memory-reproducible)). Hang 3 can be reproduced, and the app now prevents it. |
| Fault | The SDK's USB worker thread uses a Windows Portable Devices object that appears to have been freed already |
| Where | `NkdPTP.dll` > `NkRoyalmile.dll` (`SendCommand`) > `PortableDeviceApi.dll` > `PortableDeviceTypes.dll` |
| Root cause | **Not confirmed** |
| Steps to reproduce | None that work every time. All four came within a minute of starting, during repeated focus moves with live view on. |
| Effect on this app | The camera process ends. The app restarts it, reconnects, and restores the settings and live view in about 10 seconds. |

## Environment

| | |
|---|---|
| Camera | Nikon Z5 II, firmware 1.20, USB |
| Lens | AF-S Micro NIKKOR 60mm f/2.8G ED on an FTZ adapter |
| SDK | Remote SDK v2.2.0, Windows, 64-bit |
| SDK libraries | `ControlServiceLayer.dll` 2.6.1.3000, `NkdPTP.dll` 1.4.0.1001, `NkRoyalmile.dll` 1.0.0.1004 |
| Windows | Windows 11 Home 10.0.26300 |
| Windows libraries | `ucrtbase.dll` 10.0.26100.10248, `PortableDeviceApi.dll` 10.0.26100.1, `PortableDeviceTypes.dll` 10.0.26100.9711 |

## What the crashes have in common

- The crashing thread is the SDK's own USB worker, started by `NkdPTP.dll`. No code from this app is on it.
- The stacks are the same from the worker's start to `NkRoyalmile.dll` `SendCommand`, except for one call site in `NkdPTP.dll`. Crashes 2, 3 and 4 also end at exactly the same place in `PortableDeviceTypes.dll`.
- **The USB command in progress came from one of the SDK's background threads, not from this app.** In each dump, that thread is waiting in `NkdPTP.dll` for the command to finish, and it has no code from this app on its stack. For crash 2, the SDK's log points to its live view loop.
- Live view was on, and the focus had been moving just before.
- This app sends one command at a time, and waits until the camera is ready after each focus move.

## What this suggests

This is an interpretation, not a confirmed cause.

- Both faults are typical of using an object during or after its destruction. Crash 1 entered a lock that no longer looks valid, and the others called a C++ function that no longer existed.
- The object belongs to `PortableDeviceTypes.dll`, which provides the parameter collections that are passed along with each USB command.
- Since the app had no USB command of its own in progress, sending its commands one at a time can't fully prevent the crash.
- Chance seems to play a part. A run of 8 minutes and about 13,000 SDK calls, doing the same kind of work, had no crash, and then two came within 20 seconds of each other. In total: 4 crashes in about 35 minutes and 35,000 SDK calls.

**What would confirm it:** running the camera process with Windows' page heap turned on. That records where memory was freed, so it would show which code released the object too early. It hasn't been done.

## How the app copes

- The SDK runs in a process of its own (`camera/nikcam.cpp`), which is replaced after a crash or a hang.
- If the process is stuck and Windows can't end it, its last threads are ended directly, and leftovers from an earlier session are cleared before connecting (`nikcontrol/processes.py`).
- After a focus move, the app waits before asking whether the camera is ready, instead of asking continuously. This was added after crash 1, when about two thirds of all calls were such questions. Crash 2 happened with the change in place, so it's not a cure.
- Before every connect, the app deletes the pictures the camera still holds in its memory. Without that, the SDK hangs right after connecting ([hang 3](#hang-3-a-picture-left-in-the-cameras-memory-reproducible)).
- Every failure is saved with the logs and a memory dump in `.local/failures`, which is not part of the repository.

---

## Crash 1: 2026-12-16 23:22:14

| | |
|---|---|
| Exception | `0xc0000005`, access violation writing to address `0x24` |
| Process had run | 50 s, 1,869 SDK calls, of which 220 were focus moves |
| This app was doing | Waiting for a focus move to finish (500 steps nearer). It had just asked whether the camera was ready, and that call was waiting for a lock inside the SDK. |
| Recovered | Yes |
| Evidence | `.local/failures/2026-12-16T23-22-20_crash` |

Crashing thread:

```
00  ntdll.dll+0x1a12d  (function at +0x1a070)
01  ntdll.dll+0x1bd1f  (function at +0x1bb30)
02  ntdll.dll+0x1cf92  RtlEnterCriticalSection+0xf2
03  PortableDeviceTypes.dll+0x8ba7  (function at +0x8b60)
04  PortableDeviceApi.dll+0xee7c  (function at +0xee10)
05  PortableDeviceApi.dll+0xe573  (function at +0xe380)
06  NkRoyalmile.dll+0x11309  (function at +0x11240)
07  NkRoyalmile.dll+0x12cbc  SendCommand+0x2c
08  NkdPTP.dll+0x6a02  (function at +0x6610)
09  NkdPTP.dll+0x74a6  (function at +0x7320)
10  NkdPTP.dll+0x54f3  (function at +0x5300)
11  NkdPTP.dll+0x1b00  (function at +0x1a80)
12  ucrtbase.dll+0x2cd30  (function at +0x2cd00)
13  kernel32.dll+0x2dda7  BaseThreadInitThunk+0x17
14  ntdll.dll+0xc9c6c  RtlUserThreadStart+0x2c
```

## Crash 2: 2026-12-16 23:26:13

| | |
|---|---|
| Exception | `0xc0000409`, parameter 7: the C runtime ended the process after a "pure virtual function call" |
| Process had run | 55 s, 1,007 SDK calls, of which 239 were focus moves |
| This app was doing | Pausing after the SDK accepted a focus move (500 steps nearer). **It had no SDK call in progress.** |
| Recovered | Yes, live view was back 9 s after the crash |
| Evidence | `.local/failures/2026-12-16T23-26-18_crash` |

Crashing thread:

```
00  ucrtbase.dll+0xa527e  abort+0x4e
01  ucrtbase.dll+0xb2fa8  _purecall+0x18
02  ucrtbase.dll+0x6e70d  (function at +0x6e6e0)
03  PortableDeviceTypes.dll+0x4284  (function at +0x4190)
04  PortableDeviceApi.dll+0xe61c  (function at +0xe380)
05  NkRoyalmile.dll+0x11309  (function at +0x11240)
06  NkRoyalmile.dll+0x12cbc  SendCommand+0x2c
07  NkdPTP.dll+0x67aa  (function at +0x6610)
08  NkdPTP.dll+0x74a6  (function at +0x7320)
09  NkdPTP.dll+0x54f3  (function at +0x5300)
10  NkdPTP.dll+0x1b00  (function at +0x1a80)
11  ucrtbase.dll+0x2cd30  (function at +0x2cd00)
12  kernel32.dll+0x2dda7  BaseThreadInitThunk+0x17
13  ntdll.dll+0xc9c6c  RtlUserThreadStart+0x2c
```

## Crash 3: 2026-12-17 00:06:20

| | |
|---|---|
| Exception | `0xc0000409`, parameter 7: "pure virtual function call" |
| Process had run | 27 s, 571 SDK calls, of which 126 were focus moves |
| This app was doing | Looking at live view between two focus moves. The last move had been confirmed finished. **It had no SDK call in progress.** |
| How it looked | Live view went quiet. Windows spent 5 seconds writing the memory dump, so the crash was only noticed when the app tried to restart live view. |
| Recovered | Yes |
| Evidence | `.local/failures/2026-12-17T00-06-25_crash` |

Crashing thread:

```
00  ucrtbase.dll+0xa527e  abort+0x4e
01  ucrtbase.dll+0xb2fa8  _purecall+0x18
02  ucrtbase.dll+0x6e70d  (function at +0x6e6e0)
03  PortableDeviceTypes.dll+0x4284  (function at +0x4190)
04  PortableDeviceApi.dll+0xe61c  (function at +0xe380)
05  NkRoyalmile.dll+0x11309  (function at +0x11240)
06  NkRoyalmile.dll+0x12cbc  SendCommand+0x2c
07  NkdPTP.dll+0x6a02  (function at +0x6610)
08  NkdPTP.dll+0x74a6  (function at +0x7320)
09  NkdPTP.dll+0x54f3  (function at +0x5300)
10  NkdPTP.dll+0x1b00  (function at +0x1a80)
11  ucrtbase.dll+0x2cd30  (function at +0x2cd00)
12  kernel32.dll+0x2dda7  BaseThreadInitThunk+0x17
13  ntdll.dll+0xc9c6c  RtlUserThreadStart+0x2c
```

## Crash 4: 2026-12-17 00:06:39

| | |
|---|---|
| Exception | `0xc0000409`, parameter 7: "pure virtual function call" |
| Process had run | 14 s, 247 SDK calls, of which 51 were focus moves |
| This app was doing | Starting autofocus. That call was waiting for a lock inside the SDK. |
| Recovered | Yes |
| Evidence | `.local/failures/2026-12-17T00-06-44_crash` |

Crashing thread:

```
00  ucrtbase.dll+0xa527e  abort+0x4e
01  ucrtbase.dll+0xb2fa8  _purecall+0x18
02  ucrtbase.dll+0x6e70d  (function at +0x6e6e0)
03  PortableDeviceTypes.dll+0x4284  (function at +0x4190)
04  PortableDeviceApi.dll+0xe61c  (function at +0xe380)
05  NkRoyalmile.dll+0x11309  (function at +0x11240)
06  NkRoyalmile.dll+0x12cbc  SendCommand+0x2c
07  NkdPTP.dll+0x67aa  (function at +0x6610)
08  NkdPTP.dll+0x74a6  (function at +0x7320)
09  NkdPTP.dll+0x54f3  (function at +0x5300)
10  NkdPTP.dll+0x1b00  (function at +0x1a80)
11  ucrtbase.dll+0x2cd30  (function at +0x2cd00)
12  kernel32.dll+0x2dda7  BaseThreadInitThunk+0x17
13  ntdll.dll+0xc9c6c  RtlUserThreadStart+0x2c
```

---

## Hang 1: 2026-12-17 00:09

**What happened:** the program that had started the camera process was ended in the middle of a focus measurement. The camera process noticed and closed itself the normal way, with `ExitProcess`. That runs the cleanup of the SDK's libraries, which never finished.

**What it caused:**
- Windows counted the process as "already exiting", and refused to end it (`taskkill /F`: "There is no running instance of the task").
- It kept hold of something that the SDK needs. Every new process hung in `InitializeSDK`, its first real step.
- Switching the camera off and on didn't help.

**What fixed it:** ending the one thread the process had left, with `TerminateThread`. The next process connected normally.

**What changed in the app:**
- The camera process now ends itself with `TerminateProcess`, which skips that cleanup.
- If a camera process still won't end, the app ends its remaining threads.
- Camera processes left over from an earlier session are cleared before connecting.
- A start that hangs is recorded like any other failure, and tried once more.

No memory dump was saved, so what the cleanup was waiting for isn't known.

---

## Hang 2: 2026-12-17 12:39:37

| | |
|---|---|
| Running for | 3 h 31 min, during a long unattended series (focus stacks, one RAW picture every few seconds) |
| Doing | Transferring a picture to the computer, live view on |
| Kind | The transfer stopped partway. The next command then never returned. |

**What happened**, from the SDK's log and ours:

| Time | |
|---|---|
| 12:39:36.724 | `StartShooting`. It returns success after 62 ms. |
| 12:39:37.715 to 37.775 | The SDK's pre-read thread fetches a part of the picture (`CmdGetPicture`, `GetPartObjct`, 8 MB requested). The call succeeds. |
| 12:39:37.792 | The same thread logs `CmdGetPicture waiting lock`. **This is the last line in the SDK's log.** |
| 12:40:36.798 | The app gives up waiting for the picture after 60 seconds. |
| 12:40:46.829 | The app asks for `Lens Information`, which normally takes no time. The call never returns. |
| 12:40:57 | The app saves a memory dump and replaces the camera process. |

In the dump, the thread that called the SDK waits inside `ControlServiceLayer.dll` (called from +0x1dffe), and so does one of the SDK's own threads (called from +0x1ddae, through `msvcp140.dll`). That fits a lock that is never released, but which thread held it isn't known. Unlike in the crashes, no thread was in `PortableDeviceApi.dll` or `PortableDeviceTypes.dll`.

**What it caused:** the camera itself was left in a bad state. A new camera process connects, reads and changes settings, and moves the focus, but no picture arrives any more.

**What didn't help:** disconnecting and connecting again, a new camera process, and a 200 second rest.

**What fixed it:** switching the camera off and on. The app can't do that by itself, so this failure stops an unattended run.

---

## Hang 3: a picture left in the camera's memory (reproducible)

Found on 2026-12-17 while looking for a way to clear the camera after hang 2. **This is the only failure so far that happens every time.**

**The bug:** when the camera saves to the computer, each picture waits in the camera's memory until the computer collects it. If a picture is still waiting there when the SDK connects, the SDK hangs within a second or two, in whatever it's asked next.

**Steps to reproduce:**

1. With the SDK disconnected, take a picture into the camera's memory and don't collect it. The test sent the camera's own command for that, `InitiateCaptureRecInSdram` (`0x90C0`), through Windows. A transfer that the SDK abandons leaves the same thing behind.
2. Start the SDK and connect.
3. Read a few settings.

| | |
|---|---|
| Result | The SDK hung in **5 of 5** tries, 0.5 to 1 second after connecting, while reading the choices for the shutter speed or the aperture |
| SDK's log | It notices the picture right after connecting (`setCurrentImageOriginalName`, then event 12 to the app), and logs nothing more |
| Memory dump | The thread that called the SDK waits for a lock inside `ControlServiceLayer.dll` (called from +0x1dffe). **That is the same place as in hang 2.** |
| Afterwards | The app replaced the camera process, and the second connect worked each time. The first SDK session seems to have taken the picture away before it hung. |
| Evidence | `.local/failures/2026-12-17T21-29-46_hang` to `21-32-13_hang` |

**The fix:** delete what the camera holds before connecting. The SDK lists a capability for that (`DeleteDramImage`), but not for the Z5 II. So the camera process has a second mode that doesn't load the SDK at all. It sends the camera's own command, `DeleteImagesInSdram` (`0x90C3`, with 0 for "all"), through Windows' interface for portable devices:

```
nikcam.exe mtp 0x90C3 0
```

| | Hung after connecting |
|---|---|
| Picture left in memory, no delete | 5 of 5 |
| Picture left in memory, delete first | 0 of 7 |

The app now does this before every connect, including the reconnect after a failure (`clear_memory` in `nikcontrol/camera.py`). It takes about a second. If the camera refuses, the app says so and connects anyway. `get_diagnostics` shows the camera's last answer.

**What this means for hang 2:** both hangs wait at the same lock, and both involve a picture that the SDK was in the middle of collecting. So they are probably one bug, in the SDK's handling of pictures in the camera's memory. Whether the delete would also have freed the camera after hang 2 isn't known. There, a new session connected without hanging, but no picture arrived any more, and only switching the camera off and on helped. The delete is now sent in that situation too, so the next occurrence will show it.

**A side effect to know about:** a picture that was taken but not yet collected when the app connects is deleted, not downloaded.

---

## About the stack traces

They were read from the memory dumps with each library's own unwind data. No debug symbols were available. A name is shown only where a function is exported; otherwise the function's start address is given. Offsets are from the start of the library, so they can be matched to symbols for the versions listed above.

## Adding a crash

1. Run `python tools/read_crash.py .local/failures/<folder>`. It prints the exception, the stack, and the other threads inside the SDK. It also says when a crash was caused on purpose.
2. Add a section above, with the same table and the crashing thread's stack.
3. Update the summary, and check that "What the crashes have in common" still holds. Say so if it doesn't. Update the count in the README too.
4. If the library versions differ from those listed, note that in the crash's table.
5. Leave out user names, file paths and other programs. Don't attach memory dumps, because they can contain private data.
