"""The camera service with its MCP server:  python -m nikcontrol.server      (--stop ends a running one)

It owns the camera. MCP clients use http://127.0.0.1:50510/mcp, the live view window uses /window/... on the same port.
Only programs on this computer can connect, and web pages are refused.
"""
import argparse
import asyncio
import functools
import json
import logging
import os
import sys
import time
import urllib.request
from typing import Annotated, Any, Literal

import uvicorn
from mcp.server.mcpserver import Image, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field
from starlette.responses import JSONResponse, Response

from .camera import LOGS, CameraError
from .nef import BadFile
from .service import SETTINGS, Service

HOST, PORT = "127.0.0.1", int(os.environ.get("NIKCONTROL_PORT", "50510"))
EXPECTED = (CameraError, BadFile, OSError, ValueError)          # problems whose text helps the caller

svc = Service()
log = logging.getLogger("nikcontrol")
mcp_used = [0.0]

mcp = MCPServer(name="nikcontrol", title="Nikon Z5 II", instructions=(
    "Controls a Nikon Z5 II over USB. Start with get_state, and connect if needed. To act on something in view, call "
    "get_live_view_image and give x and y as pixels in that picture. For a focus stack: find_focus on the nearest and the "
    "farthest part of the subject, then run_focus_stack with those two positions and a step size, then check_stack. Focus "
    "positions count drive steps from the lens's near end stop, larger is further away. If a tool says the camera was "
    "restarted, the Nikon SDK failed and the camera has already been brought back: try again. Focus moves wear the lens: "
    "don't measure or stack more often than the job needs."))


def tool(**options):
    """Registers a tool. It runs on a thread, so that live view and other requests carry on meanwhile."""
    def wrap(fn):
        @functools.wraps(fn)
        async def run(*a, **k):
            mcp_used[0] = t = time.time()
            try:
                r = await asyncio.to_thread(fn, *a, **k)
                log.info("tool %s %s: ok, %.1f s", fn.__name__, k, time.time() - t)
                return r
            except EXPECTED as e:
                log.warning("tool %s %s: %s", fn.__name__, k, e)
                raise ToolError(str(e) or type(e).__name__) from e
        mcp.tool(**options)(run)
        return fn
    return wrap


X = Annotated[float, Field(description="pixels from the left of the last live view picture")]
Y = Annotated[float, Field(description="pixels from the top of the last live view picture")]
Units = Annotated[Literal["picture", "camera"], Field(description="'camera' if x and y are camera coordinates (6048 x 4032) instead")]
Area = Annotated[list[int] | None, Field(description="only this part: x, y, width, height in the saved picture's own pixels (6048 x 4032 at full size)")]
Folder = Annotated[str | None, Field(description="an absolute path, or a name inside the pictures folder. Default: today's date in the pictures folder")]
Notes = Annotated[dict[str, Any] | None, Field(description="anything to save with the picture, such as a position or a light level")]


def _area(a):
    if a is not None and len(a) != 4:
        raise CameraError("area needs four numbers: x, y, width, height")
    return a


# ---------------------------------------------------------------- connection
@tool()
def get_state() -> dict[str, Any]:
    """The connection, camera, lens, battery, main settings, and any running job."""
    return svc.state()


@tool()
def connect() -> dict[str, Any]:
    """Connect to the camera. Other camera programs must be closed."""
    return svc.connect()


@tool()
def disconnect() -> dict[str, Any]:
    """Release the camera, so that other programs can use it."""
    return svc.disconnect()


@tool()
def restart_camera() -> dict[str, Any]:
    """Restart the camera process and restore its settings. Only needed if the camera misbehaves without an error."""
    return svc.restart()


# ---------------------------------------------------------------- live view
@tool(structured_output=False)
def get_live_view_image(
    focus_peaking: Annotated[bool, Field(description="paint sharp edges red")] = False,
) -> list:
    """The current live view picture. Starts live view if it's off. Points given to other tools are pixels in this picture."""
    jpeg, facts = svc.picture(focus_peaking)
    return [Image(data=jpeg, format="jpeg"), json.dumps(facts)]


@tool()
def start_live_view() -> dict[str, Any]:
    """Turn live view on."""
    return svc.start_live_view()


@tool()
def stop_live_view() -> dict[str, Any]:
    """Turn live view off, which saves battery and keeps the sensor cooler."""
    return svc.stop_live_view()


@tool()
def zoom(
    width: Annotated[Literal[0, 320, 640, 1280, 2560], Field(description="how many of the image's 6048 pixels to show across; 0 shows the whole image")],
    x: Annotated[float | None, Field(description="centre the zoom here (pixels in the last live view picture)")] = None,
    y: Annotated[float | None, Field(description="centre the zoom here (pixels in the last live view picture)")] = None,
) -> dict[str, Any]:
    """Zoom live view in or out, to judge fine focus. Get a new picture before giving points again."""
    if (x is None) != (y is None):
        raise CameraError("give both x and y, or neither")
    if x is not None:
        svc.aim(x, y)
    return {"width": svc.zoom(width)}


# ---------------------------------------------------------------- focus
@tool()
def autofocus_at(x: X, y: Y, units: Units = "picture") -> dict[str, Any]:
    """Contrast autofocus at a point. The focus box goes to the nearest of the camera's focus points. Smooth areas can't be focused on."""
    return svc.autofocus(x, y, units)


@tool()
def find_focus(x: X, y: Y, units: Units = "picture") -> dict[str, Any]:
    """Measure the focus position of a point, for run_focus_stack. The point needs fine detail. Moves the lens about 30 times the first time and 12 after that, so reuse positions instead of measuring again."""
    return svc.measure_focus(x, y, units)


@tool()
def home_focus() -> dict[str, Any]:
    """Move the lens to its near end stop, focus position 0."""
    return svc.home_focus()


@tool()
def move_focus(direction: Literal["nearer", "further"], steps: Annotated[int, Field(ge=1, le=32767)]) -> dict[str, Any]:
    """Move the focus by a number of drive steps. Each separate move falls about 2 steps short, so prefer one long move."""
    return svc.move_focus(direction, steps)


# ---------------------------------------------------------------- settings
@tool()
def get_settings(
    names: Annotated[list[str] | None, Field(description="only these: " + ", ".join(SETTINGS))] = None,
) -> dict[str, Any]:
    """The camera's settings, each with its value and the choices allowed right now."""
    return svc.get_settings(names)


@tool()
def set_settings(
    settings: Annotated[dict[str, str | int | float | bool], Field(description='for example {"shutter": "1/100", "aperture": "5.6", "iso": 100}')],
) -> dict[str, Any]:
    """Change settings by the names get_settings uses, in the order given. Each one is read back to make sure it took effect."""
    return svc.set_settings(settings)


@tool()
def save_profile(name: str) -> dict[str, Any]:
    """Save the current settings under a name."""
    return svc.save_profile(name)


@tool()
def apply_profile(name: Annotated[str | None, Field(description="leave out to list the saved profiles")] = None) -> dict[str, Any]:
    """Set the camera to a saved profile, and check every value."""
    return {"profiles": svc.profiles()} if name is None else svc.apply_profile(name)


@tool()
def camera_setting(
    name: Annotated[str | None, Field(description="the SDK's name for the setting; leave out to list them")] = None,
    value: Annotated[str | int | float | None, Field(description="leave out to only read it")] = None,
    search: Annotated[str, Field(description="when listing: only names containing this")] = "",
) -> dict[str, Any]:
    """Read or change any other setting the camera has. Values are the SDK's own, and often numbers."""
    return {"settings": svc.all_settings(search)} if name is None else svc.sdk_setting(name, value)


# ---------------------------------------------------------------- pictures
@tool()
def capture(
    folder: Folder = None,
    name: Annotated[str, Field(description="file name without extension")] = "picture",
    number: Annotated[bool, Field(description="add the next free number: name_001, name_002, ...")] = False,
    autofocus: Annotated[bool, Field(description="let the camera refocus first; otherwise the focus stays where it is")] = False,
    notes: Notes = None,
) -> dict[str, Any]:
    """Take one picture and save it on this computer. Never overwrites a file."""
    return svc.capture(folder, name, number, autofocus, notes)


@tool()
def run_focus_stack(
    near: Annotated[int | None, Field(description="focus position of the nearest part of the subject, from find_focus")] = None,
    far: Annotated[int | None, Field(description="focus position of the farthest part, from find_focus")] = None,
    step: Annotated[int, Field(description="focus steps between slices; smaller for a wide aperture", ge=1)] = 25,
    extra: Annotated[int, Field(description="spare slices beyond each end, because measured positions can be off by a few dozen steps", ge=0)] = 2,
    start: Annotated[int | None, Field(description="instead of near and far: focus position of the first slice")] = None,
    slices: Annotated[int | None, Field(description="instead of near and far: how many slices")] = None,
    settle_ms: Annotated[int, Field(description="pause after each focus move, before the picture", ge=0)] = 300,
    folder: Folder = None,
    name: Annotated[str, Field(description="files are called name_f01, name_f02, ... plus name.json")] = "stack",
    number: Annotated[bool, Field(description="add the next free number to the name")] = False,
    notes: Notes = None,
    wait_s: Annotated[int, Field(description="return after this long even if the stack is still running; follow it with get_job", ge=0, le=300)] = 50,
) -> dict[str, Any]:
    """Take a focus stack, nearest slice first. Always starts from the lens's near end stop, so repeated stacks match."""
    return svc.job(svc.start_stack(folder, name, number, start, step, slices, near, far, extra, settle_ms, notes), wait_s)


@tool()
def get_job(job: str, wait_s: Annotated[int, Field(description="wait up to this long for it to finish", ge=0, le=300)] = 50) -> dict[str, Any]:
    """Progress or result of a focus stack."""
    return svc.job(job, wait_s)


@tool()
def cancel_job(job: Annotated[str | None, Field(description="leave out to cancel whatever is running")] = None) -> dict[str, Any]:
    """Stop a focus stack after the current slice. What was taken is kept in a folder called 'incomplete'."""
    return {"jobs": svc.cancel(job)}


# ---------------------------------------------------------------- checking
@tool(structured_output=False)
def get_preview(
    path: str,
    width: Annotated[int, Field(description="largest width to return", ge=100, le=2400)] = 1400,
    area: Area = None,
) -> list:
    """Show a saved picture, or part of it at full detail."""
    return [Image(data=svc.preview(path, width, _area(area)), format="jpeg")]


@tool()
def check_image(path: str, area: Area = None) -> dict[str, Any]:
    """Resolution, sharpness, and how much of the raw data is clipped. Sharpness only compares pictures of the same thing."""
    return svc.check_picture(path, _area(area))


@tool()
def check_stack(
    folder: str,
    name: str,
    points: Annotated[list[list[float]], Field(description="[x, y] camera coordinates (camera_point in find_focus's result)")],
) -> dict[str, Any]:
    """Which slice of a finished stack is sharpest at each point. 'covered' is false if the best slice is the first or last."""
    if any(len(p) != 2 for p in points):
        raise CameraError("each point needs x and y")
    return {"points": svc.check_stack(folder, name, points)}


@tool()
def get_diagnostics() -> dict[str, Any]:
    """Recent Nikon SDK failures, the folders with their logs and memory dumps, and recent messages."""
    return svc.diagnostics()


# ---------------------------------------------------------------- for the live view window
def brief():
    running = [j.info() for j in list(svc.jobs.values()) if j.state == "running"]
    return {"connected": svc.cam.is_open, "live_view": svc.cam.live, "message": svc.message, "busy": svc._doing, "running": running,
            "revision": svc.revision}


def window_closed():
    """The window gives the camera back, unless something else is using it."""
    idle = time.time() - mcp_used[0] > 600 and not any(j.state == "running" for j in svc.jobs.values())
    if idle and svc.cam.is_open:
        svc.disconnect()
    return {"released": idle}


CALLS = {"brief": brief, "describe": lambda: {k: v for k, v in svc.state().items() if k in ("camera", "lens", "battery_percent")}, "window_closed": window_closed, "stop_stack": lambda: [j.cancel.set() for j in svc.jobs.values()] and None,
         **{n: getattr(svc, n) for n in ("connect", "disconnect", "start_live_view", "stop_live_view", "get_settings", "set_settings", "zoom",
                                         "sdk_setting", "autofocus", "aim", "measure_focus", "capture", "start_stack")}}


@mcp.custom_route("/window/call", methods=["POST"])
async def window_call(request):
    body = await request.json()
    fn = CALLS.get(body.get("method"))
    if not fn:
        return JSONResponse({"error": "unknown method"}, 404)
    try:
        return JSONResponse({"result": await asyncio.to_thread(fn, **body.get("args", {}))})
    except EXPECTED as e:
        return JSONResponse({"error": str(e) or type(e).__name__})


@mcp.custom_route("/window/frame", methods=["GET"])
async def window_frame(request):
    f = await asyncio.to_thread(svc.cam.frame, float(request.query_params.get("after", 0)), 1.0)
    if not f:
        return Response(status_code=204)
    return Response(f.jpeg, media_type="image/jpeg", headers={"x-time": repr(f.time), "x-info": json.dumps(f.info)})


@mcp.custom_route("/window/shutdown", methods=["POST"])
async def shutdown(request):
    if any(j.state == "running" for j in svc.jobs.values()):
        return JSONResponse({"error": "a focus stack is running: cancel it first"}, 409)
    server.should_exit = True
    return JSONResponse({"stopping": True})


class Guard:
    """Programs on this computer may use the service; web pages may not.

    A page in a browser could otherwise send commands to a local service behind the user's back. Browsers always say which
    page a request comes from (Origin, Sec-Fetch-Site), and a page that points its own domain name at this computer
    gives itself away by the Host header."""

    def __init__(self, app):
        self.app = app

    @staticmethod
    def allowed(headers):
        def local(netloc):
            return netloc.rsplit(b":", 1)[0] in (b"127.0.0.1", b"localhost")
        origin = headers.get(b"origin")
        return (local(headers.get(b"host", b"")) and headers.get(b"sec-fetch-site", b"none") in (b"none", b"same-origin")
                and (origin is None or (origin.startswith(b"http://") and local(origin[7:]))))

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and not self.allowed(dict(scope["headers"])):
            await JSONResponse({"error": "not allowed: only programs on this computer can use this, not web pages"}, 403)(scope, receive, send)
        elif scope["type"] in ("http", "lifespan"):
            await self.app(scope, receive, send)


server = None


def main():
    global server
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--stop", action="store_true", help="end a running service")
    a = p.parse_args()
    if a.stop:
        r = urllib.request.Request(f"http://{HOST}:{PORT}/window/shutdown", b"{}")
        try:
            print(urllib.request.urlopen(r, timeout=10).read().decode())
        except OSError as e:
            sys.exit(f"could not stop it: {e}")
        return
    os.makedirs(LOGS, exist_ok=True)
    logging.basicConfig(filename=os.path.join(LOGS, "server.log"), level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s", encoding="utf-8", force=True)      # the MCP library sets up logging first
    for noisy in ("mcp", "uvicorn.access"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    app = Guard(mcp.streamable_http_app(host=HOST))
    server = uvicorn.Server(uvicorn.Config(app, HOST, PORT, log_config=None, timeout_graceful_shutdown=3))
    log.info("starting on %s:%s, pid %s", HOST, PORT, os.getpid())
    if sys.stdout:
        print(f"nikcontrol: http://{HOST}:{PORT}/mcp  (log: {os.path.join(LOGS, 'server.log')})", flush=True)
    try:
        server.run()
    finally:
        svc.cam.close()
        log.info("stopped")


if __name__ == "__main__":
    main()
