"""Sonos-flavoured SSDP responder/announcer.

async-upnp-client's server advertises a generic UPnP server header and no
Sonos-specific SSDP headers. Real Sonos responses include X-RINCON-HOUSEHOLD,
X-RINCON-BOOTSEQ, X-RINCON-VARIANT and a Sonos SERVER string; controllers may
use those to recognise the device as Sonos, so we add them here.
"""

from __future__ import annotations

import time as _time
from itertools import cycle
from typing import Any
from wsgiref.handlers import format_date_time

from async_upnp_client.const import NotificationSubType
from async_upnp_client.server import (
    HEADER_CACHE_CONTROL,
    SSDP_ADVERTISEMENT_ANNOUNCER_OPTION_HEADERS,
    SSDP_ADVERTISEMENT_ANNOUNCER_OPTIONS,
    SSDP_SEARCH_RESPONDER_OPTION_HEADERS,
    SSDP_SEARCH_RESPONDER_OPTIONS,
    SsdpAdvertisementAnnouncer,
    SsdpSearchResponder,
    UpnpServer,
    _build_advertisements,
)
from async_upnp_client.ssdp import SsdpProtocol, build_ssdp_packet
from async_upnp_client.utils import CaseInsensitiveDict

from .sonos import SONOS_SOFTWARE_VERSION, household_id


def _extra_headers() -> dict[str, str]:
    """Return Sonos identification headers shared by responses/advertisements."""
    household = household_id()
    return {
        "SERVER": f"Linux UPnP/1.0 Sonos/{SONOS_SOFTWARE_VERSION} (ZPS39)",
        "X-RINCON-HOUSEHOLD": household,
        "X-RINCON-BOOTSEQ": "1",
        "X-RINCON-VARIANT": "2",
        "HOUSEHOLD.SMARTSPEAKER.AUDIO": f"{household}.MA",
    }


def _merge_headers(base: CaseInsensitiveDict) -> CaseInsensitiveDict:
    """Merge Sonos headers into a CaseInsensitiveDict."""
    headers = CaseInsensitiveDict(dict(base))
    for key, value in _extra_headers().items():
        headers[key] = value
    return headers


class SonosSearchResponder(SsdpSearchResponder):
    """Respond to M-SEARCH with Sonos identification headers."""

    def _build_response(self, service_type: str, unique_service_name: str) -> bytes:
        _ = self
        base = {
            "CACHE-CONTROL": HEADER_CACHE_CONTROL,
            "DATE": format_date_time(_time.time()),
            "ST": service_type,
            "USN": unique_service_name,
            "EXT": "",
            "LOCATION": f"{self.device.base_uri}{self.device.device_url}",
            "BOOTID.UPNP.ORG": str(self.device.boot_id),
            "CONFIGID.UPNP.ORG": str(self.device.config_id),
        }
        merged = CaseInsensitiveDict(base)
        for key, value in _extra_headers().items():
            merged[key] = value
        return build_ssdp_packet("HTTP/1.1 200 OK", merged)


class SonosAdvertisementAnnouncer(SsdpAdvertisementAnnouncer):
    """Announce as a Sonos speaker."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        advertisements = _build_advertisements(self.target, self.device)
        self._advertisements = cycle(_merge_headers(ad) for ad in advertisements)

    def _send_byebyes(self) -> None:
        """Send ssdp:byebye with Sonos headers."""
        assert self._transport
        start_line = "NOTIFY * HTTP/1.1"
        advertisements = _build_advertisements(
            self.target, self.device, NotificationSubType.SSDP_BYEBYE
        )
        protocol = self._transport.get_protocol()
        assert isinstance(protocol, SsdpProtocol)
        for ad in advertisements:
            headers = _merge_headers(ad)
            protocol.send_ssdp_packet(build_ssdp_packet(start_line, headers), self.target)


class SonosUpnpServer(UpnpServer):
    """UpnpServer using Sonos SSDP responders/announcers."""

    async def _async_start_ssdp(self) -> None:
        """Start SSDP handling with Sonos headers."""
        assert self._device
        search_options = self.options.get(SSDP_SEARCH_RESPONDER_OPTIONS) or {}
        search_options.setdefault(SSDP_SEARCH_RESPONDER_OPTION_HEADERS, _extra_headers())
        announce_options = self.options.get(SSDP_ADVERTISEMENT_ANNOUNCER_OPTIONS) or {}
        announce_options.setdefault(SSDP_ADVERTISEMENT_ANNOUNCER_OPTION_HEADERS, _extra_headers())
        self._search_responder = SonosSearchResponder(
            self._device,
            source=self.source,
            target=self.target,
            options=search_options,
        )
        self._advertisement_announcer = SonosAdvertisementAnnouncer(
            self._device,
            source=self.source,
            target=self.target,
            options=announce_options,
        )
        await self._search_responder.async_start()
        await self._advertisement_announcer.async_start()
