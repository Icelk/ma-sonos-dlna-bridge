"""Keep one running renderer per Music Assistant player and topology in sync."""

from __future__ import annotations

import asyncio
import logging

from .backends.base import Backend
from .config import Settings
from .renderer import Renderer
from .sonos import (
    Zone,
    ZoneGroup,
    build_topology,
    household_id,
    rincon_for,
    sonos_udn,
    zone_group_state_xml,
)
from .upnp import make_udn

_LOGGER = logging.getLogger("bridge")


class RendererManager:
    """Create/remove renderers as the backend's players change."""

    def __init__(self, backend: Backend, settings: Settings, host: str, version: str) -> None:
        self.backend = backend
        self.settings = settings
        self.host = host
        self.version = version
        self.renderers: dict[str, Renderer] = {}
        self._sync_lock = asyncio.Lock()
        self._sync_pending = False
        self._skipped: dict[str, tuple[str, str]] = {}
        self.household_id = household_id()
        backend.on_change(self._on_change)

    def _on_change(self) -> None:
        for renderer in self.renderers.values():
            renderer.update()
        self.refresh_topology()
        if not self._sync_pending:
            self._sync_pending = True
            asyncio.get_running_loop().create_task(self.sync())

    async def sync(self) -> None:
        """Reconcile running renderers with the backend's players."""
        async with self._sync_lock:
            self._sync_pending = False
            players = self.backend.all_players()
            # Players MA created from our own renderers carry our UDN/RINCON as id.
            for sink in players:
                for ident in (
                    make_udn(sink.id),
                    sonos_udn(sink.id),
                    rincon_for(sink.id),
                ):
                    self.backend.ignored_ids.update((ident, ident.removeprefix("uuid:")))
            for renderer in self.renderers.values():
                for ident in (
                    renderer.udn,
                    f"{renderer.udn}_MR",
                    renderer.rincon,
                    f"{renderer.rincon}_MR",
                ):
                    self.backend.ignored_ids.update((ident, ident.removeprefix("uuid:")))

            wanted, skipped = {}, {}
            for sink in players:
                if self.backend.is_own(sink):
                    skipped[sink.id] = (sink.name, "created from this bridge's own renderer")
                elif not self.settings.wants(sink.id, sink.name):
                    skipped[sink.id] = (sink.name, "excluded in configuration")
                elif not sink.available:
                    skipped[sink.id] = (sink.name, "unavailable")
                else:
                    wanted[sink.id] = sink
            for sink_id, (name, reason) in skipped.items():
                if self._skipped.get(sink_id) != (name, reason):
                    _LOGGER.info("No renderer for '%s': %s", name, reason)
            self._skipped = skipped

            for sink_id in list(self.renderers):
                if sink_id not in wanted:
                    renderer = self.renderers.pop(sink_id)
                    _LOGGER.info("Removing renderer '%s'", renderer.friendly_name)
                    await renderer.stop()
            for sink_id, sink in wanted.items():
                if sink_id in self.renderers:
                    continue
                name = self.settings.name_template.replace("{name}", sink.name)
                renderer = Renderer(self, sink, name, self.host, self.version)
                self.renderers[sink_id] = renderer
                try:
                    await renderer.start()
                except OSError as err:
                    _LOGGER.error("Could not start renderer '%s': %s", name, err)
                    self.renderers.pop(sink_id, None)
                    continue
                _LOGGER.info(
                    "Renderer '%s' ready%s",
                    name,
                    " (Sonos mode)" if renderer.mimic_sonos else "",
                )
                _LOGGER.debug("'%s': UDN %s at %s", name, renderer.udn, renderer.location)
            self.refresh_topology()

    def current_zones(self) -> dict[str, Zone]:
        """Return virtual Sonos zones for all running renderers."""
        zones: dict[str, Zone] = {}
        players = self.backend.players()
        for sink_id, renderer in self.renderers.items():
            if sink_id in players:
                zones[sink_id] = renderer.zone
        return zones

    def current_topology(self) -> list[ZoneGroup]:
        """Return current zone groups derived from MA player state."""
        return build_topology(self.backend.players(), self.current_zones())

    def topology_xml(self) -> str:
        """Return current ZoneGroupState XML."""
        return zone_group_state_xml(self.current_topology())

    def refresh_topology(self) -> None:
        """Push topology and group state to all renderers."""
        if not self.renderers:
            return
        groups = self.current_topology()
        xml = zone_group_state_xml(groups)
        _LOGGER.debug(
            "Topology update: %s",
            " | ".join(
                f"{group.coordinator.name}: {', '.join(m.name for m in group.members)}"
                for group in groups
            ),
        )
        for renderer in self.renderers.values():
            renderer.bridge.set_topology(groups, xml)

    def sink_for_rincon(self, rincon: str) -> str | None:
        """Resolve a Sonos RINCON UUID to an MA player id."""
        target = rincon.removeprefix("uuid:").strip().upper()
        for sink_id, renderer in self.renderers.items():
            if renderer.rincon.upper() == target:
                return sink_id
        return None

    def resolve_member(self, member_id: str) -> str | None:
        """Resolve a GroupManagement MemberID to an MA player id."""
        target = member_id.strip()
        if target in self.renderers:
            return target
        if found := self.sink_for_rincon(target):
            return found
        # Allow a member location URL or raw UUID fragment.
        if "rincon_" in target.lower():
            for sink_id, renderer in self.renderers.items():
                if renderer.rincon.lower() in target.lower():
                    return sink_id
        return None

    async def stop(self) -> None:
        """Stop all renderers."""
        async with self._sync_lock:
            for renderer in self.renderers.values():
                await renderer.stop()
            self.renderers.clear()
