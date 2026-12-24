"""Virtual DLNA/Sonos MediaRenderer for one Music Assistant player.

Built on async_upnp_client's server classes (SSDP, description XML, SOAP,
GENA eventing). In Sonos mode the device describes itself as a Sonos
ZonePlayer with GroupManagement/ZoneGroupTopology so Symfonium's Sonos
grouping UI can drive Music Assistant grouping.
"""

# NOTE: no `from __future__ import annotations` here (see upnp.py).

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any
from xml.etree import ElementTree as ET

from aiohttp import web
from async_upnp_client.client import UpnpRequester
from async_upnp_client.const import DeviceIcon, DeviceInfo
from async_upnp_client.exceptions import UpnpActionError, UpnpActionErrorCode
from async_upnp_client.server import UpnpServer, UpnpServerDevice

from .backends.base import MANUFACTURER, Backend, Sink
from .services_av import (
    AVTransportService,
    ConnectionManagerService,
    GroupRenderingControlService,
    RenderingControlService,
)
from .services_sonos import (
    DevicePropertiesService,
    GroupManagementService,
    ZoneGroupTopologyService,
)
from .sonos import (
    SONOS_MANUFACTURER,
    SONOS_MODEL_NAME,
    SONOS_MODEL_NUMBER,
    SONOS_SOFTWARE_VERSION,
    Zone,
    ZoneGroup,
    find_group,
    household_id,
    rincon_for,
    sonos_udn,
    zone_group_state_xml,
)
from .sonos_ssdp import SonosUpnpServer
from .upnp import (
    AVT_TYPE,
    CONTENT_SWITCH,
    DP_TYPE,
    GM_TYPE,
    GRC_TYPE,
    ICON_DIR,
    ICON_SIZES,
    MEDIA_RENDERER_TYPE,
    PLAY_GRACE,
    RC_TYPE,
    REPO_URL,
    SONOS_DEVICE_TYPE,
    ZGT_TYPE,
    didl,
    didl_track,
    fmt_time,
    free_port,
    last_change,
    make_udn,
)

_LOGGER = logging.getLogger("bridge")

ICONS = [DeviceIcon("image/png", size, size, 24, f"/icons/icon-{size}.png") for size in ICON_SIZES]


async def _serve_icon(request: web.Request) -> web.StreamResponse:
    size = int(request.match_info["size"])
    if size not in ICON_SIZES:
        raise web.HTTPNotFound()
    return web.FileResponse(
        ICON_DIR / f"icon-{size}.png", headers={"Cache-Control": "max-age=86400"}
    )


class RendererBridge:
    """State of one renderer and its link to the backend/topology."""

    def __init__(self, backend: Backend, sink: Sink, renderer: "Renderer") -> None:
        self.backend = backend
        self.sink_id = sink.id
        self.name = renderer.friendly_name
        self.renderer = renderer
        self.uri = ""  # last URI set by the DLNA app
        self.metadata = ""
        self.next_uri = ""
        self.next_metadata = ""
        self._session = False  # MA is playing the app's URI
        self._pre_content: str | None = None
        self._session_content: str | None = None
        self._started = 0.0
        self._was_playing = False
        self._advancing = False
        self._advance_task: asyncio.Task[None] | None = None
        self._last_pos_log = -100.0
        self.device: MediaRendererDevice | None = None

    # -- state helpers -------------------------------------------------
    def sink(self) -> Sink | None:
        """Return the current Sink for this renderer."""
        return self.backend.players().get(self.sink_id)

    def in_session(self) -> bool:
        """Return True while MA is playing the DLNA app's URI."""
        return self._session

    def load(self, uri: str, metadata: str) -> None:
        """Store a URI from the app; the next Play starts it."""
        self.uri, self.metadata = uri, metadata
        self._session = False
        self.next_uri = self.next_metadata = ""

    def set_next(self, uri: str, metadata: str) -> None:
        """Store a next-track URI from the app."""
        self.next_uri, self.next_metadata = uri, metadata
        self.update()

    def starting(self) -> bool:
        """True while MA hasn't switched to the app's track yet."""
        return (
            self._session
            and self._session_content is None
            and time.monotonic() < self._started + PLAY_GRACE
        )

    def observe(self, sink: Sink | None) -> None:
        """Track whether MA still plays the app's track or has moved on."""
        if not sink:
            return
        content = sink.content_id
        was_playing = self._was_playing
        self._was_playing = sink.state == "playing"
        if self._session:
            if self._session_content is None:
                elapsed = time.monotonic() - self._started
                if content and content != self._pre_content:
                    self._session_content = content
                elif sink.state == "playing" and elapsed > CONTENT_SWITCH:
                    self._session_content = content  # same content replayed
                elif elapsed > PLAY_GRACE:
                    self._session_content = content
            elif content and content != self._session_content:
                self._end_session("Music Assistant switched to other content")
            elif (
                was_playing
                and sink.state == "idle"
                and self.next_uri
                and not self._advancing
            ):
                _LOGGER.info(
                    "%s: track ended in MA; playing queued Symfonium next track", self.name
                )
                self._advancing = True
                self._advance_task = asyncio.create_task(self._play_next())

    async def _play_next(self) -> None:
        """Play the queued UpNext URI when the current track ends."""
        try:
            uri, metadata = self.next_uri, self.next_metadata
            self.next_uri = self.next_metadata = ""
            if not uri:
                return
            self.uri, self.metadata = uri, metadata
            self._session = True
            sink = self.sink()
            self._pre_content = sink.content_id if sink else None
            self._session_content = None
            self._started = time.monotonic()
            meta = didl_track(metadata)
            _LOGGER.info("%s: playing next %s", self.name, meta.title or uri)
            await self.backend.play_url(self.sink_id, uri, meta)
        except Exception as err:
            _LOGGER.warning("%s: next track failed: %s", self.name, err)
        finally:
            self._advancing = False
            self.update()

    def _end_session(self, reason: str) -> None:
        _LOGGER.debug("%s: %s; reporting it to the DLNA app", self.name, reason)
        self._session = False
        self.uri = self.metadata = ""

    def current(self) -> tuple[str, str, float | None]:
        """Return (uri, DIDL metadata, duration) to report to the app."""
        sink = self.sink()
        duration = sink.duration if sink else None
        active = sink is not None and sink.state in ("playing", "paused")
        # The app's URI while its session runs, or while it is loaded and MA is
        # idle; otherwise what MA is actually playing.
        if self.uri and (self._session or not active):
            return self.uri, self.metadata, duration
        if sink and (sink.content_id or sink.title):
            return sink.content_id or "", didl(sink), duration
        return "", "", None

    def transport_state(self) -> str:
        """Return the UPnP transport state string."""
        sink = self.sink()
        if self.starting() and not (sink and sink.state == "playing" and self._session_content):
            return "TRANSITIONING"
        if sink and sink.state == "playing":
            return "PLAYING"
        if sink and sink.state == "paused":
            return "PAUSED_PLAYBACK"
        return "STOPPED" if self.current()[0] else "NO_MEDIA_PRESENT"

    def topology_xml(self) -> str:
        """Return current Sonos ZoneGroupState XML."""
        groups = self.renderer.manager.current_topology()
        return zone_group_state_xml(groups)

    def group_attributes(self) -> dict[str, Any]:
        """Return GetZoneGroupAttributes output for this renderer."""
        groups = self.renderer.manager.current_topology()
        group = find_group(groups, self.sink_id)
        if not group:
            return {
                "CurrentZoneGroupName": self.name,
                "CurrentZoneGroupID": f"{self.renderer.rincon}:0",
                "CurrentZonePlayerUUIDsInGroup": self.renderer.rincon,
                "CurrentMuseHouseholdId": household_id(),
            }
        return {
            "CurrentZoneGroupName": group.name,
            "CurrentZoneGroupID": group.group_id,
            "CurrentZonePlayerUUIDsInGroup": ",".join(member.rincon for member in group.members),
            "CurrentMuseHouseholdId": household_id(),
        }

    def zone_attributes(self) -> dict[str, Any]:
        """Return DeviceProperties GetZoneAttributes output."""
        return {
            "CurrentZoneName": self.name,
            "CurrentIcon": "x-rincon-roomicon:living",
            "CurrentConfiguration": "1",
            "CurrentTargetRoomName": "",
        }

    def zone_info(self) -> dict[str, Any]:
        """Return DeviceProperties GetZoneInfo output."""
        zone = self.renderer.zone
        return {
            "SerialNumber": zone.rincon,
            "SoftwareVersion": SONOS_SOFTWARE_VERSION,
            "DisplaySoftwareVersion": SONOS_SOFTWARE_VERSION,
            "HardwareVersion": "1",
            "IPAddress": self.renderer.host,
            "MACAddress": zone.mac_address,
            "CopyrightInfo": "",
            "ExtraInfo": "",
            "HTAudioIn": 0,
            "Flags": 0,
        }

    def household_id(self) -> str:
        """Return the fake Sonos household ID."""
        return household_id()

    # -- group state helpers ------------------------------------------
    def group_sink(self) -> Sink | None:
        """Return the Sink of this renderer's group coordinator."""
        groups = self.renderer.manager.current_topology()
        group = find_group(groups, self.sink_id)
        if not group:
            return self.sink()
        coordinator = self.backend.players().get(group.coordinator.sink_id)
        return coordinator or self.sink()

    def is_group_uri(self, uri: str) -> bool:
        """Return True for Sonos x-rincon group join URIs."""
        return uri.startswith(("x-rincon:", "x-rincon-queue:"))

    async def join_uri(self, uri: str) -> None:
        """Handle an x-rincon URI: this player joins the target group."""
        scheme, _, tail = uri.partition(":")
        target = tail.split("#", 1)[0].strip()
        if target.startswith("uuid:"):
            target = target.removeprefix("uuid:")
        target_id = self.renderer.manager.sink_for_rincon(target)
        if not target_id:
            raise UpnpActionError(error_code=714, error_desc="Unknown group target")
        if target_id == self.sink_id:
            return
        _LOGGER.info("%s: joining group of %s (%s)", self.name, target_id, scheme)
        self.uri = self.metadata = ""
        self.next_uri = self.next_metadata = ""
        self._session = False
        await self._run(self.backend.join_group, self.sink_id, target_id)
        self.renderer.manager.refresh_topology()

    async def become_standalone(self) -> None:
        """Handle BecomeCoordinatorOfStandaloneGroup: leave the group."""
        _LOGGER.info("%s: leaving group", self.name)
        self.uri = self.metadata = ""
        self.next_uri = self.next_metadata = ""
        self._session = False
        await self._run(self.backend.ungroup, self.sink_id)
        self.renderer.manager.refresh_topology()

    async def add_member(self, member_id: str) -> ZoneGroup | None:
        """Add a member player to this renderer's group."""
        member_sink = self.renderer.manager.resolve_member(member_id)
        if not member_sink:
            raise UpnpActionError(error_code=714, error_desc="Unknown member")
        if member_sink != self.sink_id:
            _LOGGER.info("%s: AddMember %s", self.name, member_sink)
            await self._run(self.backend.join_group, member_sink, self.sink_id)
            self.renderer.manager.refresh_topology()
        groups = self.renderer.manager.current_topology()
        return find_group(groups, self.sink_id)

    async def remove_member(self, member_id: str) -> None:
        """Remove a member player from this group."""
        member_sink = self.renderer.manager.resolve_member(member_id)
        if not member_sink:
            raise UpnpActionError(error_code=714, error_desc="Unknown member")
        _LOGGER.info("%s: RemoveMember %s", self.name, member_sink)
        await self._run(self.backend.ungroup, member_sink)
        self.renderer.manager.refresh_topology()

    # -- backend commands ---------------------------------------------
    async def _run(self, action: Callable[..., Awaitable[None]], *args: Any) -> Any:
        """Run a backend command, mapping failures to a UPnP error."""
        try:
            return await action(*args)
        except Exception as err:
            _LOGGER.warning("%s: command failed: %s", self.name, err)
            raise UpnpActionError(
                error_code=UpnpActionErrorCode.ACTION_FAILED, error_desc=str(err)
            ) from err

    async def call(self, action: Callable[..., Awaitable[None]], *args: Any) -> None:
        """Run a backend command for this renderer's player."""
        await self._run(action, self.sink_id, *args)

    async def call_group(self, action: Callable[..., Awaitable[None]], *args: Any) -> None:
        """Run a backend command for this renderer's group coordinator."""
        sink = self.group_sink()
        target = sink.id if sink else self.sink_id
        await self._run(action, target, *args)

    async def play(self) -> None:
        """Handle UPnP Play."""
        sink = self.sink()
        if self.uri and not self._session:
            meta = didl_track(self.metadata)
            _LOGGER.info("%s: playing %s", self.name, meta.title or self.uri)
            _LOGGER.debug("%s: URI %s", self.name, self.uri)
            self._session = True
            self._pre_content = sink.content_id if sink else None
            self._session_content = None
            self._started = time.monotonic()
            try:
                await self.call(self.backend.play_url, self.uri, meta)
            except UpnpActionError:
                self._session = False
                raise
        elif self.uri or (sink and (sink.content_id or sink.title)):
            await self.call(self.backend.play)  # resume what the app sees
        else:
            raise UpnpActionError(error_code=701, error_desc="No media to play")
        self.update()

    async def stop(self) -> None:
        """Handle UPnP Stop."""
        self._session = False  # Play after Stop restarts the app's URI
        self.next_uri = self.next_metadata = ""
        await self.call(self.backend.stop_playback)
        self.update()

    async def next_track(self) -> None:
        """Handle UPnP Next: prefer the Symfonium queued URI, never the MA queue."""
        if self._session:
            if self.next_uri:
                _LOGGER.info("%s: Next -> queued Symfonium URI", self.name)
                await self._play_next()
            else:
                _LOGGER.debug("%s: Next in Symfonium session without a queued URI", self.name)
            return
        await self.call(self.backend.next_track)

    async def previous_track(self) -> None:
        """Handle UPnP Previous: don't fall through to the MA queue in a session."""
        if self._session:
            _LOGGER.debug("%s: Previous in Symfonium session ignored", self.name)
            return
        await self.call(self.backend.previous_track)

    # -- UPnP event state ---------------------------------------------
    def _service(self, service_type: str) -> Any:
        """Return a UPnP service from the root or embedded device."""
        assert self.device
        service = self.device.find_service(service_type)
        if service is None:
            raise LookupError(f"Service {service_type} not registered")
        return service

    def update(self) -> None:
        """Push current state to event subscribers (LastChange)."""
        if not self.device:
            return
        sink = self.sink()
        self.observe(sink)
        uri, metadata, duration = self.current()
        avt = self._service(AVT_TYPE)
        avt.state_variable("LastChange").value = last_change(
            "urn:schemas-upnp-org:metadata-1-0/AVT/",
            {
                "TransportState": self.transport_state(),
                "NumberOfTracks": "1" if uri else "0",
                "CurrentTrack": "1" if uri else "0",
                "AVTransportURI": uri,
                "AVTransportURIMetaData": metadata,
                "NextAVTransportURI": self.next_uri,
                "NextAVTransportURIMetaData": self.next_metadata,
                "CurrentTrackURI": uri,
                "CurrentTrackMetaData": metadata,
                "CurrentTrackDuration": fmt_time(duration),
                "CurrentMediaDuration": fmt_time(duration),
                "CurrentTransportActions": "Play,Pause,Stop,Seek,Next,Previous",
            },
        )
        rc = self._service(RC_TYPE)
        rc.state_variable("LastChange").value = last_change(
            "urn:schemas-upnp-org:metadata-1-0/RCS/",
            {
                "Volume": str(sink.volume if sink else 0),
                "Mute": "1" if sink and sink.muted else "0",
            },
            channel_vars=("Volume", "Mute"),
        )
        if self.renderer.mimic_sonos:
            self._update_sonos_state(sink)

    def _update_sonos_state(self, sink: Sink | None) -> None:
        """Update Sonos GRC/DeviceProperties event variables."""
        if not self.device:
            return
        group_sink = self.group_sink()
        volume = 0
        muted = False
        if group_sink:
            volume = (
                group_sink.group_volume
                if group_sink.group_volume is not None
                else group_sink.volume
            ) or 0
            muted = bool(
                group_sink.group_volume_muted
                if group_sink.group_volume_muted is not None
                else group_sink.muted
            )
        try:
            grc = self._service(GRC_TYPE)
            grc.state_variable("GroupVolume").value = max(0, min(100, volume))
            grc.state_variable("GroupMute").value = muted
            grc.state_variable("GroupVolumeChangeable").value = True
        except Exception as err:
            _LOGGER.debug("%s: GRC update failed: %s", self.name, err)
        try:
            dp = self._service(DP_TYPE)
            dp.state_variable("IsIdle").value = bool(not sink or sink.state == "idle")
            dp.state_variable("LastChangedPlayState").value = self.transport_state()
        except Exception as err:
            _LOGGER.debug("%s: DeviceProperties update failed: %s", self.name, err)

    def set_topology(self, groups: list[ZoneGroup], xml: str) -> None:
        """Push topology/group state to Sonos services on this device."""
        if not self.renderer.mimic_sonos or not self.device:
            return
        group = find_group(groups, self.sink_id)
        try:
            zgt = self._service(ZGT_TYPE)
            zgt.state_variable("ZoneGroupState").value = xml
            zgt.state_variable("MuseHouseholdId").value = household_id()
            zgt.state_variable("ZoneGroupID").value = group.group_id if group else ""
            zgt.state_variable("ZoneGroupName").value = group.name if group else self.name
            zgt.state_variable("ZonePlayerUUIDsInGroup").value = (
                ",".join(member.rincon for member in group.members)
                if group
                else self.renderer.rincon
            )
        except Exception as err:
            _LOGGER.debug("%s: ZGT update failed: %s", self.name, err)
        try:
            gm = self._service(GM_TYPE)
            gm.state_variable("GroupCoordinatorIsLocal").value = bool(
                group and group.coordinator.sink_id == self.sink_id
            )
            gm.state_variable("LocalGroupUUID").value = group.group_id if group else ""
        except Exception as err:
            _LOGGER.debug("%s: GroupManagement update failed: %s", self.name, err)
        try:
            dp = self._service(DP_TYPE)
            dp.state_variable("ZoneName").value = self.name
            dp.state_variable("Icon").value = "x-rincon-roomicon:living"
            dp.state_variable("Configuration").value = "1"
            dp.state_variable("Invisible").value = False
            dp.state_variable("AirPlayEnabled").value = True
        except Exception as err:
            _LOGGER.debug("%s: DeviceProperties topology update failed: %s", self.name, err)


class SonosEmbeddedDevice(UpnpServerDevice):
    """Embedded Sonos MediaRenderer device (services live here, like real Sonos)."""

    EMBEDDED_DEVICES = []
    SERVICES = []

    def __init__(
        self, requester: UpnpRequester, base_uri: str, boot_id: int, config_id: int
    ) -> None:
        super().__init__(
            requester=requester, base_uri=base_uri, boot_id=boot_id, config_id=config_id
        )


class MediaRendererDevice(UpnpServerDevice):
    """UPnP device. DEVICE_DEFINITION/SERVICES are set per renderer instance."""

    EMBEDDED_DEVICES = []
    ROUTES = [web.get(r"/icons/icon-{size:\d+}.png", _serve_icon)]
    SERVICES = []
    bridge: RendererBridge

    def __init__(
        self, requester: UpnpRequester, base_uri: str, boot_id: int, config_id: int
    ) -> None:
        super().__init__(
            requester=requester, base_uri=base_uri, boot_id=boot_id, config_id=config_id
        )
        self.bridge.device = self
        for embedded in self.embedded_devices.values():
            embedded.bridge = self.bridge  # type: ignore[attr-defined]
        self.bridge.update()


class Renderer:
    """A running virtual renderer for one player."""

    def __init__(
        self,
        manager: Any,
        sink: Sink,
        friendly_name: str,
        host: str,
        version: str,
    ) -> None:
        self.manager = manager
        self.host = host
        self.sink_id = sink.id
        self.mimic_sonos = manager.settings.mimic_sonos
        self.friendly_name = friendly_name
        self.rincon = rincon_for(sink.id)
        self.udn = sonos_udn(sink.id) if self.mimic_sonos else make_udn(sink.id)
        self.bridge = RendererBridge(manager.backend, sink, self)
        self.port = free_port(host)
        if self.mimic_sonos:
            device_type = SONOS_DEVICE_TYPE
            device_url = "/xml/device_description.xml"
            device_info = DeviceInfo(
                device_type=device_type,
                friendly_name=friendly_name,
                manufacturer=SONOS_MANUFACTURER,
                manufacturer_url="http://www.sonos.com",
                model_description=SONOS_MODEL_NAME,
                model_name=SONOS_MODEL_NAME,
                model_number=SONOS_MODEL_NUMBER,
                model_url="http://www.sonos.com/products/zoneplayers/S39",
                serial_number=self.rincon,
                udn=self.udn,
                upc=None,
                presentation_url=None,
                url=device_url,
                icons=ICONS,
                xml=ET.Element("server_device"),
            )
            services = [
                DevicePropertiesService,
                ZoneGroupTopologyService,
                GroupManagementService,
            ]
            embedded_info = DeviceInfo(
                device_type=MEDIA_RENDERER_TYPE,
                friendly_name=f"{friendly_name} - Sonos Era 100 Media Renderer",
                manufacturer=SONOS_MANUFACTURER,
                manufacturer_url="http://www.sonos.com",
                model_description=SONOS_MODEL_NAME,
                model_name=SONOS_MODEL_NAME,
                model_number=SONOS_MODEL_NUMBER,
                model_url="http://www.sonos.com/products/zoneplayers/S39",
                serial_number=sink.id[:64],
                udn=f"{self.udn}_MR",
                upc=None,
                presentation_url=None,
                url=device_url,
                icons=ICONS,
                xml=ET.Element("server_device"),
            )
            embedded_cls = type(
                f"SonosMediaRenderer_{self.udn[5:13]}",
                (SonosEmbeddedDevice,),
                {
                    "DEVICE_DEFINITION": embedded_info,
                    "SERVICES": [
                        RenderingControlService,
                        ConnectionManagerService,
                        AVTransportService,
                        GroupRenderingControlService,
                    ],
                },
            )
            embedded_devices: list[type] = [embedded_cls]
        else:
            device_url = "/device.xml"
            device_info = DeviceInfo(
                device_type=MEDIA_RENDERER_TYPE,
                friendly_name=friendly_name,
                manufacturer=MANUFACTURER,
                manufacturer_url=REPO_URL,
                model_description=f"Music Assistant player '{sink.name}' bridged to DLNA",
                model_name="MA DLNA Renderer",
                model_number=version,
                model_url=REPO_URL,
                serial_number=sink.id[:64],
                udn=self.udn,
                upc=None,
                presentation_url=None,
                url=device_url,
                icons=ICONS,
                xml=ET.Element("server_device"),
            )
            services = [AVTransportService, RenderingControlService, ConnectionManagerService]
            embedded_devices = []
        self.device_url = device_url
        device_cls = type(
            f"MediaRenderer_{self.udn[5:13]}",
            (MediaRendererDevice,),
            {
                "DEVICE_DEFINITION": device_info,
                "SERVICES": services,
                "EMBEDDED_DEVICES": embedded_devices,
                "bridge": self.bridge,
            },
        )
        server_cls = SonosUpnpServer if self.mimic_sonos else UpnpServer
        self.server = server_cls(
            device_cls, (host, 0), http_port=self.port, boot_id=int(time.time()), config_id=1
        )

    @property
    def location(self) -> str:
        """Return the device description URL."""
        return f"http://{self.host}:{self.port}{self.device_url}"

    @property
    def zone(self) -> Zone:
        """Return the Zone identity used in Sonos topology."""
        return Zone(
            sink_id=self.sink_id,
            name=self.friendly_name,
            rincon=self.rincon,
            udn=self.udn,
            location=self.location,
        )

    async def start(self) -> None:
        """Start HTTP server and SSDP advertisement."""
        await self.server.async_start()

    async def stop(self) -> None:
        """Stop HTTP server and SSDP advertisement."""
        try:
            await self.server.async_stop()
        except Exception as err:
            _LOGGER.debug("Error stopping renderer %s: %s", self.friendly_name, err)

    def update(self) -> None:
        """Push renderer state to UPnP subscribers."""
        self.bridge.update()
