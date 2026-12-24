"""Backend interface: something that controls Music Assistant players."""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass, field

# Manufacturer reported by plain (non-Sonos) renderers. Players carrying it were
# created by MA/HA from our own renderers and must never be bridged again.
MANUFACTURER = "MA DLNA Bridge"


@dataclass
class TrackMetadata:
    """Metadata sent by a DLNA controller alongside a track URI."""

    title: str | None = None
    artist: str | None = None
    album: str | None = None
    image_url: str | None = None
    duration: float | None = None


@dataclass
class Sink:
    """A Music Assistant player as seen by the bridge."""

    id: str
    name: str
    available: bool = True
    state: str = "idle"  # playing | paused | idle
    volume: int = 0  # 0..100
    muted: bool = False
    position: float | None = None  # seconds at position_updated
    position_updated: float | None = None  # time.time()
    duration: float | None = None
    manufacturer: str | None = None
    identifiers: set[str] = field(default_factory=set)
    # What the player is currently playing, as reported by MA
    content_id: str | None = None
    title: str | None = None
    artist: str | None = None
    album: str | None = None
    image_url: str | None = None
    duration: float | None = None
    # Provider / grouping state from MA
    provider: str = ""
    type: str = "player"  # player | multi_channel | group | ...
    powered: bool | None = None
    group_members: list[str] = field(default_factory=list)
    synced_to: str | None = None
    active_group: str | None = None
    can_group_with: set[str] = field(default_factory=set)
    group_volume: int | None = None
    group_volume_muted: bool | None = None

    @property
    def is_group(self) -> bool:
        """Return True for dedicated MA group players."""
        return self.type == "group"

    def current_position(self) -> float:
        """Return the extrapolated playback position in seconds."""
        if self.position is None:
            return 0.0
        if self.state == "playing" and self.position_updated:
            return self.position + max(0.0, time.time() - self.position_updated)
        return self.position


ChangeCallback = Callable[[], None]


class Backend(ABC):
    """Controls MA players; reports changes through the change callback."""

    name: str

    def __init__(self) -> None:
        self._callbacks: list[ChangeCallback] = []
        self.ignored_ids: set[str] = set()

    def on_change(self, callback: ChangeCallback) -> None:
        """Register a callback fired when players are added/removed/updated."""
        self._callbacks.append(callback)

    def _notify(self) -> None:
        for callback in self._callbacks:
            callback()

    def is_own(self, sink: Sink) -> bool:
        """Return True if this player is one of our own renderers looped back."""
        if sink.manufacturer == MANUFACTURER:
            return True
        keys = {sink.id, sink.id.removeprefix("uuid:")}
        for value in sink.identifiers:
            keys.update((value, value.removeprefix("uuid:")))
        return bool(keys & self.ignored_ids)

    @abstractmethod
    async def start(self) -> bool:
        """Connect. Return False if this backend can't be used."""

    @abstractmethod
    async def stop(self) -> None:
        """Disconnect."""

    def players(self) -> dict[str, Sink]:
        """Return the current players by id (own renderers excluded)."""
        return {sink.id: sink for sink in self.all_players() if not self.is_own(sink)}

    @abstractmethod
    def all_players(self) -> list[Sink]:
        """Return all current players, including our own looped-back renderers."""

    @abstractmethod
    async def play_url(self, sink_id: str, url: str, meta: TrackMetadata | None = None) -> None:
        """Play a URL on the player, optionally with controller-supplied metadata."""

    @abstractmethod
    async def play(self, sink_id: str) -> None:
        """Resume playback."""

    @abstractmethod
    async def pause(self, sink_id: str) -> None:
        """Pause playback."""

    @abstractmethod
    async def stop_playback(self, sink_id: str) -> None:
        """Stop playback."""

    @abstractmethod
    async def seek(self, sink_id: str, position: float) -> None:
        """Seek to position in seconds."""

    @abstractmethod
    async def next_track(self, sink_id: str) -> None:
        """Skip to the next track."""

    @abstractmethod
    async def previous_track(self, sink_id: str) -> None:
        """Skip to the previous track."""

    @abstractmethod
    async def set_volume(self, sink_id: str, volume: int) -> None:
        """Set volume 0..100."""

    @abstractmethod
    async def set_mute(self, sink_id: str, muted: bool) -> None:
        """Mute or unmute."""

    @abstractmethod
    async def join_group(self, sink_id: str, target_id: str) -> None:
        """Join sink_id to the group led by target_id."""

    @abstractmethod
    async def ungroup(self, sink_id: str) -> None:
        """Remove sink_id from its group, if any."""

    @abstractmethod
    async def set_group_volume(self, sink_id: str, volume: int) -> None:
        """Set group volume 0..100."""

    @abstractmethod
    async def set_group_mute(self, sink_id: str, muted: bool) -> None:
        """Mute or unmute the whole group."""

    @abstractmethod
    async def wait_closed(self) -> None:
        """Return when the backend connection is lost."""
