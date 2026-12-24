"""Shared UPnP/Sonos constants and XML helpers."""

# NOTE: no `from __future__ import annotations` anywhere annotations are used on
# async_upnp_client action handlers; it checks annotations against real types.

import re
import socket
import uuid
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape, unescape

from async_upnp_client.const import ServiceInfo

from .backends.base import TrackMetadata

_LOGGER_NAME = "bridge"

UDN_NAMESPACE = uuid.UUID("cd809ad3-21f9-438d-9d7e-6a27f9b3a3eb")
REPO_URL = "https://github.com/peter--s/ma-dlna-renderer"

ICON_DIR = Path(__file__).parent / "icons"
ICON_SIZES = (48, 120, 256)

AVT_TYPE = "urn:schemas-upnp-org:service:AVTransport:1"
RC_TYPE = "urn:schemas-upnp-org:service:RenderingControl:1"
CM_TYPE = "urn:schemas-upnp-org:service:ConnectionManager:1"
GRC_TYPE = "urn:schemas-upnp-org:service:GroupRenderingControl:1"
GM_TYPE = "urn:schemas-upnp-org:service:GroupManagement:1"
ZGT_TYPE = "urn:schemas-upnp-org:service:ZoneGroupTopology:1"
DP_TYPE = "urn:schemas-upnp-org:service:DeviceProperties:1"

SONOS_DEVICE_TYPE = "urn:schemas-upnp-org:device:ZonePlayer:1"
MEDIA_RENDERER_TYPE = "urn:schemas-upnp-org:device:MediaRenderer:1"

SINK_PROTOCOL_INFO = ",".join(
    f"http-get:*:{mime}:*"
    for mime in (
        "audio/mpeg",
        "audio/mp3",
        "audio/flac",
        "audio/x-flac",
        "audio/wav",
        "audio/x-wav",
        "audio/L16",
        "audio/aac",
        "audio/mp4",
        "audio/x-m4a",
        "audio/ogg",
        "audio/vnd.dlna.adts",
        "audio/*",
    )
)

# How long Play may take before MA reports "playing". Meanwhile we report
# TRANSITIONING so controllers don't mistake it for end-of-track.
PLAY_GRACE = 15.0
# How long MA may keep reporting the previous content after we started ours.
CONTENT_SWITCH = 5.0


def make_udn(sink_id: str) -> str:
    """Return the stable plain DLNA UDN for a player."""
    return f"uuid:{uuid.uuid5(UDN_NAMESPACE, sink_id)}"


def fmt_time(seconds: float | None) -> str:
    """Format seconds as H:MM:SS."""
    seconds = int(seconds or 0)
    return f"{seconds // 3600}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}"


def parse_time(value: str) -> float:
    """Parse H:MM:SS or M:SS into seconds."""
    parts = [float(p) for p in value.strip().split(":")]
    total = 0.0
    for part in parts:
        total = total * 60 + part
    return total


def _didl_text(metadata: str, tag: str) -> str | None:
    """Return the first text of a DIDL tag, unescaped."""
    match = re.search(rf"<{tag}[^>]*>(.*?)</{tag}>", metadata or "", re.S)
    if not match:
        return None
    return unescape(match.group(1)).strip() or None


def didl_track(metadata: str) -> TrackMetadata:
    """Return title/artist/album/cover from DIDL-Lite metadata (tolerant)."""
    art_urls = [
        unescape(match).strip()
        for match in re.findall(
            r"<upnp:albumArtURI[^>]*>(.*?)</upnp:albumArtURI>", metadata or "", re.S
        )
    ]
    image_url = next((url for url in art_urls if url.startswith(("http://", "https://"))), None)
    if image_url is None and art_urls:
        image_url = art_urls[0] or None
    duration: float | None = None
    res_match = re.search(r"<res\b[^>]*\bduration=\"([^\"]+)\"", metadata or "", re.S)
    if res_match:
        try:
            duration = parse_time(unescape(res_match.group(1)))
        except ValueError:
            duration = None
    return TrackMetadata(
        title=_didl_text(metadata, "dc:title"),
        artist=_didl_text(metadata, "upnp:artist") or _didl_text(metadata, "dc:creator"),
        album=_didl_text(metadata, "upnp:album"),
        image_url=image_url,
        duration=duration,
    )


def didl_title(metadata: str) -> str | None:
    """Return dc:title from DIDL-Lite metadata."""
    return didl_track(metadata).title


def free_port(host: str) -> int:
    """Return a free TCP port chosen by the OS."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((host, 0))
        return sock.getsockname()[1]


def didl(sink: Any) -> str:
    """Build DIDL-Lite metadata describing what MA is playing."""
    parts = [f"<dc:title>{escape(sink.title or sink.content_id or '')}</dc:title>"]
    if sink.artist:
        parts.append(f"<upnp:artist>{escape(sink.artist)}</upnp:artist>")
        parts.append(f"<dc:creator>{escape(sink.artist)}</dc:creator>")
    if sink.album:
        parts.append(f"<upnp:album>{escape(sink.album)}</upnp:album>")
    if sink.image_url:
        parts.append(f"<upnp:albumArtURI>{escape(sink.image_url)}</upnp:albumArtURI>")
    parts.append("<upnp:class>object.item.audioItem.musicTrack</upnp:class>")
    if sink.content_id:
        parts.append(
            f'<res protocolInfo="http-get:*:audio/*:*" duration="{fmt_time(sink.duration)}">'
            f"{escape(sink.content_id)}</res>"
        )
    return (
        '<DIDL-Lite xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/" '
        'xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/">'
        f'<item id="0" parentID="-1" restricted="1">{"".join(parts)}</item></DIDL-Lite>'
    )


def last_change(
    namespace: str,
    values: dict[str, str],
    channel_vars: tuple[str, ...] = (),
) -> str:
    """Build a UPnP LastChange event XML payload."""
    event = ET.Element("Event", xmlns=namespace)
    instance = ET.SubElement(event, "InstanceID", val="0")
    for name, value in values.items():
        attrs = {"val": value}
        if name in channel_vars:
            attrs["channel"] = "Master"
        ET.SubElement(instance, name, attrs)
    return ET.tostring(event, encoding="unicode")


def service_info(
    service_id_name: str,
    service_type: str,
    control_path: str,
    scpd_name: str,
) -> ServiceInfo:
    """Return a Sonos-style service definition (discovery paths, IDs)."""
    return ServiceInfo(
        service_id=f"urn:upnp-org:serviceId:{service_id_name}",
        service_type=service_type,
        control_url=f"/{control_path}/Control",
        event_sub_url=f"/{control_path}/Event",
        scpd_url=f"/xml/{scpd_name}1.xml",
        xml=ET.Element("server_service"),
    )


def bridge_of(service: Any) -> Any:
    """Return the RendererBridge attached to a service instance."""
    return service.device.bridge
