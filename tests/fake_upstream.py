"""A fake HDHomeRun for tests: streams MPEG-TS packets over httpx.MockTransport, one "tuner" per connection."""

from __future__ import annotations

import asyncio

import httpx


class _Body(httpx.AsyncByteStream):
    def __init__(self, up: FakeUpstream):
        self.up = up
        self.closed = False
        up.active += 1

    async def __aiter__(self):
        n = 0
        while not self.closed:
            yield self.up.chunk
            n += 1
            if self.up.max_chunks and n >= self.up.max_chunks:
                return
            await asyncio.sleep(self.up.interval)

    async def aclose(self) -> None:
        if not self.closed:
            self.closed = True
            self.up.active -= 1


class FakeUpstream:
    def __init__(self) -> None:
        self.chunk = b"T" * 188 * 8
        self.interval = 0.01
        self.max_chunks = 0  # 0 = endless
        self.opened: list[str] = []  # path of every connection attempt
        self.refusals: dict[str, str] = {}  # path -> "X-HDHomeRun-Error" value (served with HTTP 503)
        self.active = 0  # connections currently open
        self.transport = httpx.MockTransport(self._handler)

    def _handler(self, req: httpx.Request) -> httpx.Response:
        path = req.url.path
        self.opened.append(path)
        error = self.refusals.get(path) or ("805 All Tuners In Use" if "busy" in path else "")
        if error:
            return httpx.Response(503, headers={"X-HDHomeRun-Error": error})
        return httpx.Response(200, headers={"content-type": "video/mpeg"}, stream=_Body(self))

    def count(self, path: str) -> int:
        return self.opened.count(path)
