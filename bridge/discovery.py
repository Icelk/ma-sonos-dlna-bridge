"""Find the Music Assistant server and the local IP to advertise on."""

from __future__ import annotations

import asyncio
import logging
import socket

import aiohttp
from zeroconf import ServiceStateChange
from zeroconf.asyncio import AsyncServiceBrowser, AsyncServiceInfo, AsyncZeroconf

_LOGGER = logging.getLogger(__name__)

MA_DEFAULT_PORT = 8095
MA_ZEROCONF_TYPE = "_mass._tcp.local."


def local_ip() -> str:
    """Return the IP of the interface used for the LAN (no traffic is sent)."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        try:
            sock.connect(("239.255.255.250", 1900))  # SSDP multicast group
            return sock.getsockname()[0]
        except OSError:
            return "127.0.0.1"


async def _from_zeroconf(timeout: float = 5.0) -> str | None:
    """Browse mDNS for a Music Assistant server."""
    found: asyncio.Future[str] = asyncio.get_running_loop().create_future()
    aiozc = AsyncZeroconf()

    tasks: set[asyncio.Task[None]] = set()

    async def resolve(name: str) -> None:
        info = AsyncServiceInfo(MA_ZEROCONF_TYPE, name)
        if not await info.async_request(aiozc.zeroconf, 3000):
            return
        base_url = (info.properties or {}).get(b"base_url")
        if base_url:
            url = base_url.decode()
        elif addresses := info.parsed_addresses():
            url = f"http://{addresses[0]}:{info.port}"
        else:
            return
        if not found.done():
            found.set_result(url.rstrip("/"))

    def on_change(zeroconf, service_type, name, state_change) -> None:
        if state_change is ServiceStateChange.Added:
            task = asyncio.create_task(resolve(name))
            tasks.add(task)
            task.add_done_callback(tasks.discard)

    browser = AsyncServiceBrowser(aiozc.zeroconf, [MA_ZEROCONF_TYPE], handlers=[on_change])
    try:
        url = await asyncio.wait_for(found, timeout)
        _LOGGER.info("Found Music Assistant via zeroconf at %s", url)
        return url
    except TimeoutError:
        return None
    finally:
        await browser.async_cancel()
        await aiozc.async_close()


async def find_music_assistant(
    session: aiohttp.ClientSession,
    configured: str | None,
) -> str | None:
    """Resolve the MA URL: configured URL, then zeroconf."""
    if configured:
        return configured
    return await _from_zeroconf()
