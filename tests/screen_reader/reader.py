"""Uses the page like a person with a keyboard and a screen reader.

Keys go through the X server, so Orca and Firefox get them as from a real keyboard.
The connection to Firefox only opens pages, signs in and reads the state.
"""

import asyncio
import json
import os
import subprocess
import time

import websockets

BASE_URL = os.environ.get("BASE_URL", "http://localhost:8000")
SPEECH_LOG = os.environ["SPEECH_LOG"]
FIRST = 8  # Seconds to wait for the first words. A big page can delay them.
QUIET = 1.5  # Seconds without new speech, after which Orca has finished.

FOCUS = """(() => {
  const e = document.activeElement;
  const text = e.getAttribute("aria-label") || e.id || e.textContent;
  return `${e.tagName.toLowerCase()} ${text.trim().replace(/\\s+/g, " ").slice(0, 60)}`;
})()"""


class Reader:
    def __init__(self, socket):
        self.socket = socket
        self.last_id = 0

    async def _command(self, method, **params):
        self.last_id += 1
        await self.socket.send(
            json.dumps({"id": self.last_id, "method": method, "params": params})
        )
        while True:
            answer = json.loads(await self.socket.recv())
            if answer.get("id") == self.last_id:
                if answer["type"] == "error":
                    raise RuntimeError(answer)
                return answer["result"]

    async def start(self):
        await self._command("session.new", capabilities={})
        tree = await self._command("browsingContext.getTree")
        self.context = tree["contexts"][0]["context"]

    async def js(self, code):
        answer = await self._command(
            "script.evaluate",
            expression=code,
            target={"context": self.context},
            awaitPromise=True,
        )
        if answer["type"] == "exception":
            raise RuntimeError(answer["exceptionDetails"]["text"])
        return answer["result"].get("value")

    async def _speech_since(self, position, longest):
        """What was said from this position in the file, when Orca goes quiet."""
        end = time.monotonic() + longest
        size, changed, quiet = position, time.monotonic(), FIRST
        while time.monotonic() < end:
            await asyncio.sleep(0.05)
            if (new := os.path.getsize(SPEECH_LOG)) != size:
                size, changed, quiet = new, time.monotonic(), QUIET
            elif time.monotonic() - changed > quiet:
                break
        with open(SPEECH_LOG, "rb") as file:
            file.seek(position)
            return file.read().decode().splitlines()

    async def open(self, path, longest=20):
        position = os.path.getsize(SPEECH_LOG)
        await self._command(
            "browsingContext.navigate",
            context=self.context,
            url=BASE_URL + path,
            wait="complete",
        )
        # After opening a page the focus is in the address bar.
        window = subprocess.run(
            ["xdotool", "search", "--onlyvisible", "--class", "firefox"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.split()[-1]
        self._xdotool("windowactivate", "--sync", window)
        for _ in range(3):
            if await self.js("document.hasFocus()"):
                break
            self._xdotool("key", "F6")
            await asyncio.sleep(0.3)
        return await self._speech_since(position, longest)

    async def sign_in(self, username, password, accessible=True):
        await self.open("/konta/login/")
        await self.js(f"""(() => {{
              const field = document.querySelector("[name=password]");
              document.querySelector("[name=login]").value = {json.dumps(username)};
              field.value = {json.dumps(password)};
              field.form.submit();
            }})()""")
        await self._wait_until("!location.pathname.startsWith('/konta/login')")
        if accessible:
            await self.accessible_mode()

    async def accessible_mode(self):
        await self.js(
            """document.querySelector('form[action="/ui-mode/"] button').click()"""
        )
        await self._wait_until("document.documentElement.dataset.uiMode === 'wcag'")

    async def _wait_until(self, code, seconds=15):
        for _ in range(seconds * 5):
            await asyncio.sleep(0.2)
            try:
                if await self.js(f"document.readyState === 'complete' && {code}"):
                    return
            except RuntimeError:  # The page is changing.
                pass
        raise RuntimeError(f"Not true after {seconds} s: {code}")

    async def focus(self, selector, longest=15):
        """Moves the focus as Tab would, without going through the whole page."""
        position = os.path.getsize(SPEECH_LOG)
        found = await self.js(f"""(() => {{
              const element = document.querySelector({json.dumps(selector)});
              element?.focus();
              return element !== null && document.activeElement === element;
            }})()""")
        if not found:
            raise RuntimeError(f"Cannot focus {selector}")
        return await self._speech_since(position, longest)

    async def press(self, *keys, longest=15):
        position = os.path.getsize(SPEECH_LOG)
        self._xdotool("key", "--delay", "80", *keys)
        return await self._speech_since(position, longest)

    async def type(self, text, longest=15):
        position = os.path.getsize(SPEECH_LOG)
        self._xdotool("type", "--delay", "60", text)
        return await self._speech_since(position, longest)

    async def focused(self):
        return await self.js(FOCUS)

    @staticmethod
    def _xdotool(*args):
        subprocess.run(["xdotool", *args], check=True, stdout=subprocess.DEVNULL)


async def connect():
    # Firefox answers here as soon as it has written the address to its log.
    url = f"ws://127.0.0.1:{os.environ['REMOTE_PORT']}/session"
    reader = Reader(await websockets.connect(url, max_size=None))
    await reader.start()
    return reader
