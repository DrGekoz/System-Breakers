"""Minimal Chrome DevTools Protocol client (websockets) for Cloudflare-protected pages.

Chrome's --headless mode gets challenged, so this drives a REAL headed Chrome on a
dedicated debug profile (Joe's documented preference: port 9222, own user-data-dir).
Never touches the user's own Chrome instance.
"""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import websockets

CHROME_CANDIDATES = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
]
PORT = int(os.environ.get("DRS_CDP_PORT", "9222"))
PROFILE = Path(os.environ.get("DRS_CDP_PROFILE",
                              str(Path.home() / "AppData/Local/hermes/cache/scratch/cdp-pixabay")))


def chrome_path() -> str:
    for cand in CHROME_CANDIDATES:
        if Path(cand).is_file():
            return cand
    raise SystemExit("chrome.exe not found")


def cdp_up() -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json/version", timeout=3) as r:
            return r.status == 200
    except Exception:
        return False


def ensure_chrome() -> None:
    if cdp_up():
        return
    PROFILE.mkdir(parents=True, exist_ok=True)
    subprocess.Popen([
        chrome_path(), f"--remote-debugging-port={PORT}",
        f"--user-data-dir={PROFILE}",
        "--no-first-run", "--no-default-browser-check",
        "--disable-features=Translate,ChromeWhatsNewUI",
        "--window-size=1280,900", "about:blank",
    ], creationflags=0x00000008 | 0x00000200)  # DETACHED_PROCESS|NEW_PROCESS_GROUP
    for _ in range(60):
        if cdp_up():
            return
        time.sleep(1)
    raise SystemExit("chrome did not expose CDP")


def _http(path: str):
    with urllib.request.urlopen(f"http://127.0.0.1:{PORT}{path}", timeout=10) as r:
        return json.loads(r.read().decode("utf-8"))


async def _connect(ws_url: str):
    return await websockets.connect(ws_url, max_size=64 * 1024 * 1024, open_timeout=20)


class Page:
    """One CDP page target."""

    def __init__(self, ws, target_id: str):
        self.ws = ws
        self.target_id = target_id
        self._id = 0

    async def _send(self, method: str, **params):
        self._id += 1
        mid = self._id
        await self.ws.send(json.dumps({"id": mid, "method": method, "params": params}))
        while True:
            raw = await asyncio.wait_for(self.ws.recv(), timeout=90)
            msg = json.loads(raw)
            if msg.get("id") == mid:
                if "error" in msg:
                    raise RuntimeError(f"{method}: {msg['error']}")
                return msg.get("result", {})

    async def goto(self, url: str, settle: float = 3.0):
        await self._send("Page.navigate", url=url)
        await asyncio.sleep(settle)

    async def js(self, expr: str):
        res = await self._send("Runtime.evaluate", expression=expr,
                               returnByValue=True, awaitPromise=True)
        return res.get("result", {}).get("value")

    async def close(self):
        try:
            await self.ws.close()
        except Exception:
            pass


async def new_page(url: str = "about:blank") -> Page:
    ver = _http("/json/version")
    browser_ws = ver["webSocketDebuggerUrl"]
    ws = await _connect(browser_ws)
    pg = Page(ws, "browser")
    res = await pg._send("Target.createTarget", url=url)
    tid = res["targetId"]
    await ws.close()
    for _ in range(40):
        for t in _http("/json"):
            if t.get("id") == tid and t.get("webSocketDebuggerUrl"):
                page_ws = await _connect(t["webSocketDebuggerUrl"])
                page = Page(page_ws, tid)
                await page._send("Page.enable")
                await page._send("Runtime.enable")
                return page
        await asyncio.sleep(0.5)
    raise RuntimeError("could not attach to new target")


def run(coro):
    return asyncio.run(coro)
