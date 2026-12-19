"""Sonos-style identities and ZoneGroupTopology generation.

Music Assistant owns the actual grouping/sync; we present its players and
group membership as Sonos zones so Symfonium's Sonos UI can drive them.
"""

from __future__ import annotations

import hashlib
import zlib
from dataclasses import dataclass
from xml.etree import ElementTree as ET

from .backends.base import Sink

SONOS_MANUFACTURER = "Sonos, Inc."
SONOS_MODEL_NAME = "Sonos Era 100"
SONOS_MODEL_NUMBER = "S39"
SONOS_SOFTWARE_VERSION = "79.1-53290"

_HASH_NAMESPACE = b"ma-sonos-dlna-bridge"


def _digest(value: str, length: int) -> str:
    return hashlib.sha1(_HASH_NAMESPACE + value.encode()).hexdigest()[:length].upper()


def rincon_for(sink_id: str) -> str:
    """Return a stable Sonos RINCON UUID for an MA player."""
    return f"RINCON_{_digest(sink_id, 12)}01400"


def sonos_udn(sink_id: str) -> str:
    """Return the Sonos-style UDN for an MA player."""
    return f"uuid:{rincon_for(sink_id)}"


def plain_udn(sink_id: str) -> str:
    """Return the plain DLNA UDN for an MA player."""
    from .renderer import make_udn

    return make_udn(sink_id)


def household_id() -> str:
    """Return a stable fake Sonos household ID."""
    return f"Sonos_MA_{_digest('household', 24)}"


@dataclass(frozen=True)
class Zone:
    """One virtual Sonos zone backed by an MA player."""

    sink_id: str
    name: str
    rincon: str
    udn: str
    location: str

    @property
    def mac_address(self) -> str:
        """Return a fake colon-separated MAC derived from the RINCON serial."""
        serial = self.rincon.removeprefix("RINCON_").removesuffix("01400")
        serial = serial.ljust(12, "0")
        return ":".join(serial[i : i + 2] for i in range(0, 12, 2))


@dataclass(frozen=True)
class ZoneGroup:
    """A group of virtual Sonos zones with one coordinator."""

    group_id: str
    coordinator: Zone
    members: tuple[Zone, ...]

    @property
    def name(self) -> str:
        """Return the group name shown by controllers."""
        return self.coordinator.name

    @property
    def member_ids(self) -> tuple[str, ...]:
        """Return member sink ids."""
        return tuple(member.sink_id for member in self.members)


def _resolve_coordinator(sink_id: str, parent: dict[str, str]) -> str:
    """Follow parent links to the group coordinator (cycles fall back to self)."""
    seen: set[str] = set()
    current = sink_id
    while current in parent and parent[current] != current:
        if current in seen:
            return sink_id
        seen.add(current)
        current = parent[current]
    return current


def build_topology(sinks: dict[str, Sink], zones: dict[str, Zone]) -> list[ZoneGroup]:
    """Derive Sonos zone groups from the current MA player grouping state."""
    present = {sink_id: sink for sink_id, sink in sinks.items() if sink_id in zones}
    parent = {sink_id: sink_id for sink_id in present}

    for sink_id, sink in present.items():
        if sink.synced_to and sink.synced_to in present:
            parent[sink_id] = sink.synced_to
        elif sink.active_group and sink.active_group in present:
            parent[sink_id] = sink.active_group

    # Leaders/group players explicitly list their members in MA.
    for sink_id, sink in present.items():
        if sink.synced_to:
            continue
        for member_id in sink.group_members:
            if member_id in present and member_id != sink_id:
                parent[member_id] = sink_id

    grouped: dict[str, list[str]] = {}
    for sink_id in present:
        coordinator = _resolve_coordinator(sink_id, parent)
        if coordinator not in present:
            coordinator = sink_id
        grouped.setdefault(coordinator, []).append(sink_id)

    groups: list[ZoneGroup] = []
    for coordinator_id, member_ids in grouped.items():
        member_set = set(member_ids) | {coordinator_id}
        coordinator = zones[coordinator_id]
        ordered = [coordinator]
        ordered.extend(
            zones[sink_id]
            for sink_id in sorted(
                member_set - {coordinator_id}, key=lambda x: zones[x].name.lower()
            )
        )
        seed = ",".join(sorted(member.rincon for member in ordered))
        group_num = zlib.crc32(seed.encode()) & 0x7FFFFFFF
        groups.append(
            ZoneGroup(
                group_id=f"{coordinator.rincon}:{group_num}",
                coordinator=coordinator,
                members=tuple(ordered),
            )
        )
    groups.sort(key=lambda group: group.coordinator.name.lower())
    return groups


def find_group(groups: list[ZoneGroup], sink_id: str) -> ZoneGroup | None:
    """Return the group containing the given player."""
    for group in groups:
        if group.coordinator.sink_id == sink_id:
            return group
    for group in groups:
        if any(member.sink_id == sink_id for member in group.members):
            return group
    return None


def zone_group_state_xml(groups: list[ZoneGroup]) -> str:
    """Build the ZoneGroupState XML payload returned by ZoneGroupTopology."""
    root = ET.Element("ZoneGroupState")
    zone_groups = ET.SubElement(root, "ZoneGroups")
    for group in groups:
        group_el = ET.SubElement(
            zone_groups,
            "ZoneGroup",
            {"Coordinator": group.coordinator.rincon, "ID": group.group_id},
        )
        for member in group.members:
            ET.SubElement(
                group_el,
                "ZoneGroupMember",
                {
                    "UUID": member.rincon,
                    "Location": member.location,
                    "ZoneName": member.name,
                    "Icon": "",
                    "Configuration": "1",
                    "SoftwareVersion": SONOS_SOFTWARE_VERSION,
                    "SWGen": "2",
                    "MinCompatibleVersion": "79.0-00000",
                    "LegacyCompatibleVersion": "58.0-00000",
                    "BootSeq": "1",
                    "WirelessMode": "0",
                    "WirelessLeafOnly": "0",
                    "BehindWifiExtender": "0",
                    "WifiEnabled": "1",
                    "EthLink": "1",
                    "Orientation": "0",
                    "RoomCalibrationState": "4",
                    "SecureRegState": "3",
                    "VoiceConfigState": "0",
                    "MicEnabled": "0",
                    "AirPlayEnabled": "1",
                    "IdleState": "1",
                    "MoreInfo": "",
                    "SSLPort": "1443",
                    "HHSSLPort": "1843",
                },
            )
    ET.SubElement(root, "VanishedDevices")
    return ET.tostring(root, encoding="unicode")
