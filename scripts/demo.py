"""Run fake Music Assistant players for testing the bridge without a real MA server.

Usage (from the repo root):
    .venv/bin/python scripts/demo.py

Optional environment:
    DEMO_AUDIO_PLAYER=mpv|ffplay  Play cast URLs on this machine (auto-detected).
    DEMO_LOG_SOAP=1               Log every incoming SOAP action and body.
    LOG_LEVEL=debug               Enable bridge/UPnP debug logging.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bridge.backends.base import Backend, Sink, TrackMetadata
from bridge.config import Settings
from bridge.discovery import local_ip
from bridge.manager import RendererManager

LOG = logging.getLogger("demo")


class DemoBackend(Backend):
    """In-memory players; optionally plays cast URLs locally with mpv/ffplay."""

    name = "demo"

    def __init__(self) -> None:
        super().__init__()
        self.sinks = {
            "living": Sink(
                id="living",
                name="Living Room",
                volume=35,
                group_members=["living", "kitchen"],
            ),
            "kitchen": Sink(id="kitchen", name="Kitchen", volume=25, synced_to="living"),
            "office": Sink(id="office", name="Office", volume=20),
            "aux2": Sink(id="aux2", name="Receiver AUX-2", volume=45),
        }
        self.player = shutil.which(os.environ.get("DEMO_AUDIO_PLAYER", "mpv")) or shutil.which(
            "ffplay"
        )
        self._audio_proc: subprocess.Popen[bytes] | None = None
        self._audio_sink: str | None = None
        self._watch_task: asyncio.Task[None] | None = None

    # -- local audio playback (dev convenience) ------------------------
    def _stop_audio(self) -> None:
        if self._audio_proc and self._audio_proc.poll() is None:
            self._audio_proc.terminate()
            try:
                self._audio_proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self._audio_proc.kill()
        self._audio_proc = None
        self._audio_sink = None

    def _start_audio(self, sink_id: str, url: str, volume: int, start: float) -> None:
        self._stop_audio()
        if not self.player or not url or url.startswith("x-"):
            return
        if Path(self.player).name.startswith("mpv"):
            cmd = [
                self.player,
                "--no-video",
                "--no-terminal",
                "--force-window=no",
                f"--volume={int(volume)}",
            ]
            if start > 0:
                cmd.append(f"--start={start}")
            cmd.append(url)
        else:
            cmd = [
                self.player,
                "-nodisp",
                "-autoexit",
                "-loglevel",
                "quiet",
                "-volume",
                str(int(volume)),
            ]
            if start > 0:
                cmd += ["-ss", str(start)]
            cmd.append(url)
        LOG.info("DEMO audio: %s <url>", " ".join(cmd[:-1]))
        try:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except OSError as err:
            LOG.warning("DEMO audio failed: %s", err)
            return
        self._audio_proc = proc
        self._audio_sink = sink_id
        self._watch_task = asyncio.create_task(self._watch_audio(sink_id, proc))

    async def _watch_audio(self, sink_id: str, proc: subprocess.Popen[bytes]) -> None:
        """Treat local audio ending as MA returning the player to idle."""
        while proc.poll() is None:
            await asyncio.sleep(0.25)
        if proc is not self._audio_proc or self._audio_sink != sink_id:
            return
        self._audio_proc = None
        self._audio_sink = None
        sink = self.sinks.get(sink_id)
        if sink and sink.state == "playing":
            sink.state = "idle"
            sink.content_id = None
            sink.position = 0.0
            self._notify()

    # -- Backend API ----------------------------------------------------
    async def start(self) -> bool:
        return True

    async def stop(self) -> None:
        self._stop_audio()

    def all_players(self) -> list[Sink]:
        return list(self.sinks.values())

    async def play_url(self, sink_id: str, url: str, meta: TrackMetadata | None = None) -> None:
        title = meta.title if meta else None
        LOG.info("DEMO play_url %s: %s (%s)", sink_id, title, url)
        sink = self.sinks[sink_id]
        sink.state = "playing"
        sink.content_id = url
        sink.title = title or "Demo track"
        sink.image_url = meta.image_url if meta else None
        sink.artist = "Demo artist"
        sink.album = "Demo album"
        sink.duration = 180
        sink.position = 0.0
        sink.position_updated = time.time()
        self._start_audio(sink_id, url, sink.volume, 0)
        self._notify()

    async def play(self, sink_id: str) -> None:
        LOG.info("DEMO play %s", sink_id)
        sink = self.sinks[sink_id]
        sink.position_updated = time.time()
        sink.state = "playing"
        if sink.content_id:
            self._start_audio(sink_id, sink.content_id, sink.volume, sink.position or 0)
        self._notify()

    async def pause(self, sink_id: str) -> None:
        LOG.info("DEMO pause %s", sink_id)
        sink = self.sinks[sink_id]
        position = sink.current_position()
        self._stop_audio()
        sink.position = position
        sink.position_updated = time.time()
        sink.state = "paused"
        self._notify()

    async def stop_playback(self, sink_id: str) -> None:
        LOG.info("DEMO stop %s", sink_id)
        self._stop_audio()
        sink = self.sinks[sink_id]
        sink.state = "idle"
        sink.content_id = None
        sink.position = 0.0
        sink.position_updated = time.time()
        self._notify()

    async def seek(self, sink_id: str, position: float) -> None:
        LOG.info("DEMO seek %s %s", sink_id, position)
        sink = self.sinks[sink_id]
        sink.position = position
        sink.position_updated = time.time()
        if sink.state == "playing" and sink.content_id:
            self._start_audio(sink_id, sink.content_id, sink.volume, position)
        self._notify()

    async def next_track(self, sink_id: str) -> None:
        LOG.info("DEMO next %s", sink_id)
        self._stop_audio()

    async def previous_track(self, sink_id: str) -> None:
        LOG.info("DEMO previous %s", sink_id)
        self._stop_audio()

    async def set_volume(self, sink_id: str, volume: int) -> None:
        LOG.info("DEMO volume %s -> %s", sink_id, volume)
        self.sinks[sink_id].volume = volume
        self._notify()

    async def set_mute(self, sink_id: str, muted: bool) -> None:
        LOG.info("DEMO mute %s -> %s", sink_id, muted)
        self.sinks[sink_id].muted = muted
        self._notify()

    async def join_group(self, sink_id: str, target_id: str) -> None:
        LOG.info("DEMO join %s into %s", sink_id, target_id)
        if sink_id == target_id:
            return
        child = self.sinks[sink_id]
        target = self.sinks[target_id]
        child.synced_to = target_id
        members = list(target.group_members) or [target_id]
        if sink_id not in members:
            members.append(sink_id)
        target.group_members = members
        self._notify()

    async def ungroup(self, sink_id: str) -> None:
        LOG.info("DEMO ungroup %s", sink_id)
        sink = self.sinks[sink_id]
        for other in self.sinks.values():
            if other.synced_to == sink_id:
                other.synced_to = None
        if sink.synced_to:
            leader = self.sinks.get(sink.synced_to)
            if leader and sink_id in leader.group_members:
                leader.group_members.remove(sink_id)
        sink.synced_to = None
        sink.group_members = []
        self._notify()

    async def set_group_volume(self, sink_id: str, volume: int) -> None:
        LOG.info("DEMO group volume %s -> %s", sink_id, volume)
        self.sinks[sink_id].group_volume = volume
        self._notify()

    async def set_group_mute(self, sink_id: str, muted: bool) -> None:
        LOG.info("DEMO group mute %s -> %s", sink_id, muted)
        self.sinks[sink_id].group_volume_muted = muted
        self._notify()

    async def wait_closed(self) -> None:
        await asyncio.Event().wait()


def _install_soap_logging() -> None:
    """Log every incoming SOAP action (including ones that fail parsing)."""
    import async_upnp_client.server as srv

    original = srv._parse_action_body

    async def parse_action(service, request):
        body = await request.text()
        LOG.info(
            "SOAP %s %s",
            service.service_type,
            request.headers.get("SOAPAction"),
        )
        LOG.debug("SOAP body: %s", body[:1500])
        return await original(service, request)

    srv._parse_action_body = parse_action


async def main() -> None:
    log_level = os.environ.get("LOG_LEVEL", "info").upper()
    logging.basicConfig(
        level=logging.WARNING,
        format="%(asctime)s %(levelname)s (%(name)s) %(message)s",
    )
    logging.getLogger("bridge").setLevel(log_level)
    logging.getLogger("demo").setLevel(log_level)
    if log_level == "DEBUG":
        logging.getLogger("async_upnp_client.traffic.upnp").setLevel(logging.DEBUG)
    if os.environ.get("DEMO_LOG_SOAP"):
        _install_soap_logging()

    host = local_ip()
    backend = DemoBackend()
    settings = Settings(name_template="{name} (MA)", mimic_sonos=True)
    manager = RendererManager(backend, settings, host, "0.1.0-demo")
    await manager.sync()
    LOG.info("DEMO READY on %s (audio player: %s)", host, backend.player or "none")
    for renderer in manager.renderers.values():
        LOG.info("  %s -> %s (UDN %s)", renderer.friendly_name, renderer.location, renderer.udn)
    await asyncio.Event().wait()


if __name__ == "__main__":
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(main())
