"""Entry point: python -m bridge."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import signal

import aiohttp

from .backends.base import Backend
from .backends.ma import MaBackend
from .config import Settings, get_version
from .discovery import find_music_assistant, local_ip
from .manager import RendererManager

_LOGGER = logging.getLogger("bridge")
RETRY_SECONDS = 30


async def select_backend(session: aiohttp.ClientSession, settings: Settings) -> Backend | None:
    """Connect to Music Assistant."""
    url = await find_music_assistant(session, settings.ma_url)
    if not url:
        _LOGGER.error(
            "Music Assistant not found. Set MA_URL (e.g. http://192.168.1.10:8095) "
            "or make sure mDNS discovery works."
        )
        return None
    if not settings.ma_token:
        _LOGGER.error(
            "Music Assistant found at %s, but connecting needs a token. Create a long-lived "
            "token in Music Assistant (Settings > Profile > Long-lived access tokens) and "
            "set MA_TOKEN.",
            url,
        )
        return None
    ma = MaBackend(url, settings.ma_token)
    if await ma.start():
        _LOGGER.info("Using backend: Music Assistant at %s", url)
        return ma
    return None


async def run(settings: Settings, stop: asyncio.Event) -> None:
    """Main retry loop."""
    async with aiohttp.ClientSession() as session:
        version = await get_version(session)
        _LOGGER.info("Music Assistant Sonos/DLNA bridge v%s starting", version)
        host = settings.host or local_ip()
        _LOGGER.info(
            "Advertising renderers on %s (mode: %s)",
            host,
            "Sonos mimic" if settings.mimic_sonos else "plain DLNA",
        )

        while not stop.is_set():
            backend = await select_backend(session, settings)
            if backend:
                manager = RendererManager(backend, settings, host, version)
                await manager.sync()
                if not manager.renderers:
                    _LOGGER.warning(
                        "No Music Assistant players available (check include/exclude settings)"
                    )
                closed = asyncio.create_task(backend.wait_closed())
                stopped = asyncio.create_task(stop.wait())
                await asyncio.wait({closed, stopped}, return_when=asyncio.FIRST_COMPLETED)
                closed.cancel()
                stopped.cancel()
                await manager.stop()
                await backend.stop()
            if not stop.is_set():
                _LOGGER.info("Retrying in %d seconds", RETRY_SECONDS)
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(stop.wait(), RETRY_SECONDS)
        _LOGGER.info("Stopped")


def main() -> None:
    """Run the bridge from environment configuration."""
    settings = Settings.load()
    # Libraries only log warnings and errors; the selected level applies to the
    # bridge itself. DLNA apps poll constantly, so library debug output would flood the log.
    logging.basicConfig(
        level=logging.WARNING,
        format="%(asctime)s %(levelname)s (%(name)s) %(message)s",
    )
    logging.getLogger("bridge").setLevel(settings.log_level.upper())

    async def _main() -> None:
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, stop.set)
        await run(settings, stop)

    asyncio.run(_main())


if __name__ == "__main__":
    main()
