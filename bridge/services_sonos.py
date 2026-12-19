"""Sonos-specific services: GroupManagement, ZoneGroupTopology, DeviceProperties."""

# NOTE: no `from __future__ import annotations` here (see upnp.py).

import logging

from async_upnp_client.server import (
    UpnpServerService,
    callable_action,
    create_event_var,
    create_state_var,
)

from .sonos import SONOS_SOFTWARE_VERSION
from .upnp import DP_TYPE, GM_TYPE, ZGT_TYPE, bridge_of, service_info

_LOGGER = logging.getLogger("bridge")


class GroupManagementService(UpnpServerService):
    """GroupManagement:1 - join/remove speakers from a group."""

    SERVICE_DEFINITION = service_info(
        "GroupManagement", GM_TYPE, "GroupManagement", "GroupManagement"
    )
    STATE_VARIABLE_DEFINITIONS = {
        "A_ARG_TYPE_MemberID": create_state_var("string"),
        "A_ARG_TYPE_BootSeq": create_state_var("string", default="0"),
        "A_ARG_TYPE_ResultCode": create_state_var("i4"),
        "A_ARG_TYPE_DesiredSourceAreaIds": create_state_var("string"),
        "CurrentTransportSettings": create_state_var("string", default=""),
        "CurrentURI": create_state_var("string", default=""),
        "GroupUUIDJoined": create_state_var("string", default=""),
        "VolumeAVTransportURI": create_event_var("string", default=""),
        "ResetVolumeAfter": create_event_var("boolean", default="0"),
        "GroupCoordinatorIsLocal": create_event_var("boolean", default="0"),
        "LocalGroupUUID": create_event_var("string", default=""),
        "SourceAreaIds": create_state_var("string", default=""),
        "VirtualLineInGroupID": create_event_var("string", default=""),
    }

    @callable_action(
        name="AddMember",
        in_args={"MemberID": "A_ARG_TYPE_MemberID", "BootSeq": "A_ARG_TYPE_BootSeq"},
        out_args={
            "CurrentTransportSettings": "CurrentTransportSettings",
            "CurrentURI": "CurrentURI",
            "GroupUUIDJoined": "GroupUUIDJoined",
            "ResetVolumeAfter": "ResetVolumeAfter",
            "VolumeAVTransportURI": "VolumeAVTransportURI",
        },
    )
    async def add_member(self, MemberID: str, BootSeq: str) -> dict:
        bridge = bridge_of(self)
        _LOGGER.info("%s: AddMember %s", bridge.name, MemberID)
        group = await bridge.add_member(MemberID)
        uri, _metadata, _duration = bridge.current()
        return {
            "CurrentTransportSettings": "",
            "CurrentURI": uri or "",
            "GroupUUIDJoined": group.group_id if group else "",
            "ResetVolumeAfter": False,
            "VolumeAVTransportURI": "",
        }

    @callable_action(
        name="RemoveMember",
        in_args={"MemberID": "A_ARG_TYPE_MemberID"},
        out_args={},
    )
    async def remove_member(self, MemberID: str) -> dict:
        bridge = bridge_of(self)
        _LOGGER.info("%s: RemoveMember %s", bridge.name, MemberID)
        await bridge.remove_member(MemberID)
        return {}

    @callable_action(
        name="ReportTrackBufferingResult",
        in_args={
            "MemberID": "A_ARG_TYPE_MemberID",
            "ResultCode": "A_ARG_TYPE_ResultCode",
        },
        out_args={},
    )
    async def report_track_buffering_result(self, MemberID: str, ResultCode: int) -> dict:
        return {}

    @callable_action(
        name="SetSourceAreaIds",
        in_args={"DesiredSourceAreaIds": "A_ARG_TYPE_DesiredSourceAreaIds"},
        out_args={},
    )
    async def set_source_area_ids(self, DesiredSourceAreaIds: str) -> dict:
        return {}


class ZoneGroupTopologyService(UpnpServerService):
    """ZoneGroupTopology:1 - Sonos grouping topology."""

    SERVICE_DEFINITION = service_info(
        "ZoneGroupTopology", ZGT_TYPE, "ZoneGroupTopology", "ZoneGroupTopology"
    )
    STATE_VARIABLE_DEFINITIONS = {
        "ZoneGroupState": create_event_var("string", default=""),
        "ZoneGroupID": create_event_var("string", default=""),
        "ZoneGroupName": create_event_var("string", default=""),
        "ZonePlayerUUIDsInGroup": create_event_var("string", default=""),
        "MuseHouseholdId": create_event_var("string", default=""),
        "AlarmRunSequence": create_event_var("string", default=""),
        "AreasUpdateID": create_event_var("string", default=""),
        "AvailableSoftwareUpdate": create_event_var("string", default=""),
        "NetsettingsUpdateID": create_event_var("string", default=""),
        "SourceAreasUpdateID": create_event_var("string", default=""),
        "ThirdPartyMediaServersX": create_event_var("string", default=""),
        "DiagnosticID": create_state_var("ui4", default="0"),
        # action argument / output helper state variables
        "UpdateType": create_state_var("string", allowed=["All", "Software"]),
        "CachedOnly": create_state_var("boolean"),
        "Version": create_state_var("string"),
        "UpdateItem": create_state_var("string"),
        "UpdateURL": create_state_var("string"),
        "Flags": create_state_var("ui4"),
        "ExtraOptions": create_state_var("string"),
        "MobileDeviceName": create_state_var("string"),
        "MobileDeviceUDN": create_state_var("string"),
        "MobileIPAndPort": create_state_var("string"),
        "DeviceUUID": create_state_var("string"),
        "DesiredAction": create_state_var(
            "string", allowed=["Remove", "TopologyMonitorProbe", "VerifyThenRemoveSystemwide"]
        ),
        "IncludeControllers": create_state_var("boolean"),
        "Type": create_state_var("string"),
        "CurrentZoneGroupName": create_state_var("string"),
        "CurrentZoneGroupID": create_state_var("string"),
        "CurrentZonePlayerUUIDsInGroup": create_state_var("string"),
        "CurrentMuseHouseholdId": create_state_var("string"),
    }

    @callable_action(
        name="GetZoneGroupState",
        in_args={},
        out_args={"ZoneGroupState": "ZoneGroupState"},
    )
    async def get_zone_group_state(self) -> dict:
        return {"ZoneGroupState": bridge_of(self).topology_xml()}

    @callable_action(
        name="GetZoneGroupAttributes",
        in_args={},
        out_args={
            "CurrentZoneGroupName": "CurrentZoneGroupName",
            "CurrentZoneGroupID": "CurrentZoneGroupID",
            "CurrentZonePlayerUUIDsInGroup": "CurrentZonePlayerUUIDsInGroup",
            "CurrentMuseHouseholdId": "CurrentMuseHouseholdId",
        },
    )
    async def get_zone_group_attributes(self) -> dict:
        return bridge_of(self).group_attributes()

    @callable_action(
        name="CheckForUpdate",
        in_args={
            "UpdateType": "UpdateType",
            "CachedOnly": "CachedOnly",
            "Version": "Version",
        },
        out_args={"UpdateItem": "UpdateItem"},
    )
    async def check_for_update(self, UpdateType: str, CachedOnly: bool, Version: str) -> dict:
        return {"UpdateItem": ""}

    @callable_action(
        name="BeginSoftwareUpdate",
        in_args={
            "UpdateURL": "UpdateURL",
            "Flags": "Flags",
            "ExtraOptions": "ExtraOptions",
        },
        out_args={},
    )
    async def begin_software_update(
        self, UpdateURL: str, Flags: int, ExtraOptions: str
    ) -> dict:
        return {}

    @callable_action(
        name="RegisterMobileDevice",
        in_args={
            "MobileDeviceName": "MobileDeviceName",
            "MobileDeviceUDN": "MobileDeviceUDN",
            "MobileIPAndPort": "MobileIPAndPort",
        },
        out_args={},
    )
    async def register_mobile_device(
        self, MobileDeviceName: str, MobileDeviceUDN: str, MobileIPAndPort: str
    ) -> dict:
        return {}

    @callable_action(name="ReportAlarmStartedRunning", in_args={}, out_args={})
    async def report_alarm_started_running(self) -> dict:
        return {}

    @callable_action(
        name="ReportUnresponsiveDevice",
        in_args={"DeviceUUID": "DeviceUUID", "DesiredAction": "DesiredAction"},
        out_args={},
    )
    async def report_unresponsive_device(self, DeviceUUID: str, DesiredAction: str) -> dict:
        return {}

    @callable_action(
        name="SubmitDiagnostics",
        in_args={"IncludeControllers": "IncludeControllers", "Type": "Type"},
        out_args={"DiagnosticID": "DiagnosticID"},
    )
    async def submit_diagnostics(self, IncludeControllers: bool, Type: str) -> dict:
        return {"DiagnosticID": 0}


class DevicePropertiesService(UpnpServerService):
    """DeviceProperties:1 - speaker identity and zone attributes."""

    SERVICE_DEFINITION = service_info(
        "DeviceProperties", DP_TYPE, "DeviceProperties", "DeviceProperties"
    )
    STATE_VARIABLE_DEFINITIONS = {
        "CurrentZoneName": create_state_var("string", default=""),
        "CurrentIcon": create_state_var("string", default=""),
        "CurrentConfiguration": create_state_var("string", default="1"),
        "CurrentTargetRoomName": create_state_var("string", default=""),
        "SerialNumber": create_state_var("string", default=""),
        "SoftwareVersion": create_state_var("string", default=SONOS_SOFTWARE_VERSION),
        "DisplaySoftwareVersion": create_state_var("string", default=""),
        "HardwareVersion": create_state_var("string", default=""),
        "IPAddress": create_state_var("string", default=""),
        "MACAddress": create_state_var("string", default=""),
        "CopyrightInfo": create_state_var("string", default=""),
        "ExtraInfo": create_state_var("string", default=""),
        "HTAudioIn": create_state_var("ui4", default="0"),
        "Flags": create_state_var("ui4", default="0"),
        "CurrentHouseholdID": create_state_var("string", default=""),
        "CurrentLEDState": create_state_var("string", allowed=["On", "Off"], default="Off"),
        "CurrentButtonLockState": create_state_var(
            "string", allowed=["On", "Off"], default="Off"
        ),
        "ZoneName": create_event_var("string", default=""),
        "Icon": create_event_var("string", default=""),
        "Configuration": create_event_var("string", default="1"),
        "Invisible": create_event_var("boolean", default="0"),
        "AirPlayEnabled": create_event_var("boolean", default="1"),
        "IsIdle": create_event_var("boolean", default="1"),
        "LastChangedPlayState": create_event_var("string", default="STOPPED"),
    }

    @callable_action(
        name="GetZoneAttributes",
        in_args={},
        out_args={
            "CurrentZoneName": "CurrentZoneName",
            "CurrentIcon": "CurrentIcon",
            "CurrentConfiguration": "CurrentConfiguration",
            "CurrentTargetRoomName": "CurrentTargetRoomName",
        },
    )
    async def get_zone_attributes(self) -> dict:
        return bridge_of(self).zone_attributes()

    @callable_action(
        name="GetZoneInfo",
        in_args={},
        out_args={
            "SerialNumber": "SerialNumber",
            "SoftwareVersion": "SoftwareVersion",
            "DisplaySoftwareVersion": "DisplaySoftwareVersion",
            "HardwareVersion": "HardwareVersion",
            "IPAddress": "IPAddress",
            "MACAddress": "MACAddress",
            "CopyrightInfo": "CopyrightInfo",
            "ExtraInfo": "ExtraInfo",
            "HTAudioIn": "HTAudioIn",
            "Flags": "Flags",
        },
    )
    async def get_zone_info(self) -> dict:
        return bridge_of(self).zone_info()

    @callable_action(
        name="GetHouseholdID",
        in_args={},
        out_args={"CurrentHouseholdID": "CurrentHouseholdID"},
    )
    async def get_household_id(self) -> dict:
        return {"CurrentHouseholdID": bridge_of(self).household_id()}

    @callable_action(
        name="GetLEDState",
        in_args={},
        out_args={"CurrentLEDState": "CurrentLEDState"},
    )
    async def get_led_state(self) -> dict:
        return {"CurrentLEDState": "Off"}

    @callable_action(
        name="GetButtonLockState",
        in_args={},
        out_args={"CurrentButtonLockState": "CurrentButtonLockState"},
    )
    async def get_button_lock_state(self) -> dict:
        return {"CurrentButtonLockState": "Off"}
