"""Puck's two web pages in the tests: the dashboard's own script and the voice tuner's, as they are, run in Node on a
stand-in document (page/dom.js) against a real dashboard on this machine. A test says what somebody at the page does and
sees, as a scenario in JavaScript (page/dashboard.js and page/tuner.js say what one may use), and looks at what it
returns. Until 2026-12-22 nothing ran the dashboard's page at all: only what it asks for was tested.

(Not a real browser: what a page looks like, its sound and its canvas aren't seen here.)"""

import asyncio
import json
import os
import shutil
import sys
import unittest
from pathlib import Path

from aiohttp import web
from aiohttp.test_utils import TestServer

sys.path.insert(0, str(Path(__file__).parent))   # (the suite runs from tests/: "tests." isn't a package there)
import test_dash  # noqa: E402

from puck_server import dash  # noqa: E402

HERE = Path(__file__).resolve().parent / "page"
TUNER = Path(__file__).resolve().parents[2] / "voice-tuner"
NODE = shutil.which("node")
needs_node = unittest.skipUnless(NODE, "Node isn't installed here: the page's code can't be run")


async def run(script: str, scenario: str, *args: str, tz: str = "", timeout: float = 60):
    """What the scenario returned. AssertionError, with what the page had on it, when it didn't get to its end."""
    p = await asyncio.create_subprocess_exec(
        NODE, str(HERE / script), *args, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE, env={**os.environ, **({"TZ": tz} if tz else {})})
    try:
        out, err = await asyncio.wait_for(p.communicate(scenario.encode()), timeout)
    except TimeoutError:
        p.kill()
        raise AssertionError(f"the page was still at it after {timeout:g} s") from None
    if p.returncode != 0 or b"\n@@" not in out:
        raise AssertionError(f"{err.decode()[-3000:]}\n{out.decode()[-1000:]}")
    return json.loads(out.decode().rsplit("\n@@", 1)[1])


@needs_node
class Pages(test_dash.Dash):
    """A dashboard with somebody at it."""

    async def page(self, scenario: str, at: str = "", tz: str = "", **acts):
        """The dashboard's page, opened at an address of its own ("#/notebook"), in a browser in the time zone `tz`.
        acts: what the scenario may have happen on Puck's side meanwhile, by name: page.act("name")."""
        base = str(self.client.make_url("")).rstrip("/")
        async with _acts(acts) as at_puck:
            return await run("dashboard.js", (f"// start at: {at}\n" if at else "") + scenario,
                             str(dash.STATIC / "app.js"), base, self.token, at_puck, tz=tz)

    async def tuner(self, scenario: str):
        """The dashboard's Voice tab."""
        return await run("tuner.js", scenario, str(TUNER), str(self.client.make_url("")).rstrip("/"), self.token)


async def public_tuner(scenario: str):
    """The tuner as the public web page: on no Puck."""
    return await run("tuner.js", scenario, str(TUNER), "", "")


class _acts:
    """A server of its own for what a scenario may do on Puck's side: the dashboard under test stays as it is."""

    def __init__(self, acts: dict) -> None:
        self.acts, self.server = acts, None

    async def __aenter__(self) -> str:
        if not self.acts:
            return ""

        async def act(request: web.Request) -> web.Response:
            out = self.acts[request.match_info["name"]]()
            return web.json_response(await out if asyncio.iscoroutine(out) else out)
        app = web.Application()
        app.router.add_post("/{name}", act)
        self.server = TestServer(app)
        await self.server.start_server()
        return str(self.server.make_url("")).rstrip("/")

    async def __aexit__(self, *exc) -> None:
        if self.server is not None:
            await self.server.close()
