"""Backend talking to Music Assistant directly.

Uses the official music-assistant-client. Needs the MA URL (auto-detected via
mDNS if not configured) and a long-lived MA token (MA schema >= 28 requires auth).
"""

from __future__ import annotations

import asyncio
import logging

from music_assistant_client import MusicAssistantClient
from music_assistant_models.enums import EventType, PlayerType, QueueOption

from .base import Backend, Sink, TrackMetadata

_LOGGER = logging.getLogger(__name__)

PLAYER_EVENTS = (
    EventType.PLAYER_ADDED,
    EventType.PLAYER_UPDATED,
    EventType.PLAYER_REMOVED,
)

# Player types that do not produce audio for a room.
SKIP_TYPES = {
    PlayerType.DISPLAY,
    PlayerType.LIGHT,
    PlayerType.SOURCE,
    PlayerType.VISUALIZER,
}


class MaBackend(Backend):
    """Control MA players over the MA WebSocket API."""

    name = "ma"

    def __init__(self, url: str, token: str) -> None:
        super().__init__()
        self.url = url
        self._client = MusicAssistantClient(url, None, token=token)
        self._listener: asyncio.Task[None] | None = None

    async def start(self) -> bool:
        ready = asyncio.Event()
        self._listener = asyncio.create_task(self._client.start_listening(ready))
        waiter = asyncio.create_task(ready.wait())
        done, _ = await asyncio.wait(
            {self._listener, waiter},
            timeout=30,
            return_when=asyncio.FIRST_COMPLETED,
        )
        waiter.cancel()
        if not ready.is_set():
            if self._listener in done and (err := self._listener.exception()):
                _LOGGER.error("Cannot connect to Music Assistant at %s: %s", self.url, err)
            else:
                _LOGGER.error("Timed out connecting to Music Assistant at %s", self.url)
            await self.stop()
            return False
        info = self._client.server_info
        _LOGGER.info(
            "Connected to Music Assistant %s at %s",
            info.server_version if info else "?",
            self.url,
        )
        self._client.subscribe(lambda _event: self._notify(), PLAYER_EVENTS)
        return True

    async def stop(self) -> None:
        await self._client.disconnect()
        if self._listener:
            self._listener.cancel()
            self._listener = None

    async def wait_closed(self) -> None:
        if self._listener:
            await asyncio.shield(self._listener)

    def all_players(self) -> list[Sink]:
        sinks = []
        for player in self._client.players.players:
            if not player.enabled or player.hide_in_ui or player.type in SKIP_TYPES:
                continue
            media = player.current_media
            # MA's Player.elapsed_time comes from the active output protocol and can be
            # 0/None/lagging on some protocols (e.g. Sendspin/AirPlay) even while the
            # queue/media has the real position. Prefer the media anchor when present.
            position = player.elapsed_time
            position_updated = player.elapsed_time_last_updated
            if media is not None and media.elapsed_time is not None:
                position = media.elapsed_time
                position_updated = media.elapsed_time_last_updated
            sinks.append(
                Sink(
                    id=player.player_id,
                    name=player.name,
                    available=player.available,
                    state=str(player.playback_state.value),
                    volume=player.volume_level or 0,
                    muted=bool(player.volume_muted),
                    position=position,
                    position_updated=position_updated,
                    duration=media.duration if media else None,
                    manufacturer=player.device_info.manufacturer,
                    identifiers=set(player.device_info.identifiers.values()),
                    content_id=media.uri if media else None,
                    title=media.title if media else None,
                    artist=media.artist if media else None,
                    album=media.album if media else None,
                    image_url=media.image_url if media else None,
                    provider=player.provider,
                    type=str(player.type.value),
                    powered=player.powered,
                    group_members=list(player.group_members),
                    synced_to=player.synced_to,
                    active_group=player.active_group,
                    can_group_with=set(player.can_group_with),
                    group_volume=player.group_volume,
                    group_volume_muted=player.group_volume_muted,
                )
            )
        return sinks

    @staticmethod
    def _track_payload(url: str, meta: TrackMetadata) -> dict:
        """Build a MA Track payload so the controller's title/cover reach MA."""
        payload: dict = {
            "item_id": url,
            "provider": "builtin",
            "name": meta.title or url,
            "version": "",
            "uri": f"builtin://track/{url}",
            "is_playable": True,
            "media_type": "track",
            "duration": meta.duration or 0,
            "provider_mappings": [
                {
                    "item_id": url,
                    "provider_domain": "builtin",
                    "provider_instance": "builtin",
                    "available": True,
                }
            ],
        }
        metadata: dict = {}
        if meta.image_url:
            metadata["images"] = [
                {
                    "type": "thumb",
                    "path": meta.image_url,
                    "provider": "builtin",
                    "remotely_accessible": True,
                }
            ]
        if metadata:
            payload["metadata"] = metadata
        if meta.artist:
            payload["artists"] = [
                {
                    "item_id": f"artist:{meta.artist}",
                    "provider": "builtin",
                    "name": meta.artist,
                    "media_type": "artist",
                }
            ]
        if meta.album:
            payload["album"] = {
                "item_id": f"album:{meta.album}",
                "provider": "builtin",
                "name": meta.album,
                "media_type": "album",
            }
        return payload

    async def play_url(self, sink_id: str, url: str, meta: TrackMetadata | None = None) -> None:
        queue = await self._client.player_queues.get_active_queue(sink_id)
        queue_id = queue.queue_id if queue else sink_id
        _LOGGER.info("MA play_url on queue %s: %s", queue_id, meta.title if meta else url)
        media: str | dict = url
        if meta and (meta.title or meta.artist or meta.album or meta.image_url or meta.duration):
            media = self._track_payload(url, meta)
        # DLNA means "play this now"; replace the queue so playback stops when the
        # track ends and the DLNA app can send its next track.
        try:
            await self._client.player_queues.play_media(
                queue_id, media, option=QueueOption.REPLACE
            )
        except Exception as err:
            if media is url:
                raise
            _LOGGER.warning(
                "MA rejected the metadata track payload for %s (%s); retrying as plain URL",
                meta.title if meta else url,
                err,
            )
            await self._client.player_queues.play_media(
                queue_id, url, option=QueueOption.REPLACE
            )

    async def play(self, sink_id: str) -> None:
        await self._client.players.play(sink_id)

    async def pause(self, sink_id: str) -> None:
        await self._client.players.pause(sink_id)

    async def stop_playback(self, sink_id: str) -> None:
        await self._client.players.stop(sink_id)

    async def seek(self, sink_id: str, position: float) -> None:
        await self._client.players.seek(sink_id, int(position))

    async def next_track(self, sink_id: str) -> None:
        await self._client.players.next_track(sink_id)

    async def previous_track(self, sink_id: str) -> None:
        await self._client.players.previous_track(sink_id)

    async def set_volume(self, sink_id: str, volume: int) -> None:
        await self._client.players.volume_set(sink_id, volume)

    async def set_mute(self, sink_id: str, muted: bool) -> None:
        await self._client.players.volume_mute(sink_id, muted)

    async def join_group(self, sink_id: str, target_id: str) -> None:
        await self._client.players.group(sink_id, target_id)

    async def ungroup(self, sink_id: str) -> None:
        await self._client.players.ungroup(sink_id)

    async def set_group_volume(self, sink_id: str, volume: int) -> None:
        await self._client.players.group_volume(sink_id, volume)

    async def set_group_mute(self, sink_id: str, muted: bool) -> None:
        await self._client.players.group_volume_mute(sink_id, muted)
