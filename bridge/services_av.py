"""AVTransport, RenderingControl, ConnectionManager and GroupRenderingControl."""

# NOTE: no `from __future__ import annotations` here (see upnp.py).

import logging

from async_upnp_client.exceptions import UpnpActionError
from async_upnp_client.server import (
    UpnpServerService,
    callable_action,
    create_event_var,
    create_state_var,
)

from .upnp import (
    AVT_TYPE,
    CM_TYPE,
    GRC_TYPE,
    RC_TYPE,
    SINK_PROTOCOL_INFO,
    bridge_of,
    fmt_time,
    parse_time,
    service_info,
)

_LOGGER = logging.getLogger("bridge")

NOT_IMPL = ["NOT_IMPLEMENTED"]


class AVTransportService(UpnpServerService):
    """AVTransport:1 with Sonos extensions."""

    SERVICE_DEFINITION = service_info(
        "AVTransport", AVT_TYPE, "MediaRenderer/AVTransport", "AVTransport"
    )
    STATE_VARIABLE_DEFINITIONS = {
        "A_ARG_TYPE_InstanceID": create_state_var("string", default="0"),
        "A_ARG_TYPE_SeekMode": create_state_var(
            "string", allowed=["REL_TIME", "ABS_TIME", "TRACK_NR"]
        ),
        "A_ARG_TYPE_SeekTarget": create_state_var("string"),
        "AVTransportURI": create_state_var("string", default=""),
        "AVTransportURIMetaData": create_state_var("string", default=""),
        "NextAVTransportURI": create_state_var("string", default=""),
        "NextAVTransportURIMetaData": create_state_var("string", default=""),
        "CurrentTrack": create_state_var("ui4", default="0"),
        "NumberOfTracks": create_state_var("ui4", default="0"),
        "CurrentTrackURI": create_state_var("string", default=""),
        "CurrentTrackMetaData": create_state_var("string", default=""),
        "CurrentTrackDuration": create_state_var("string", default="0:00:00"),
        "CurrentMediaDuration": create_state_var("string", default="0:00:00"),
        "RelativeTimePosition": create_state_var("string", default="0:00:00"),
        "AbsoluteTimePosition": create_state_var("string", default="0:00:00"),
        "RelativeCounterPosition": create_state_var("i4", default="2147483647"),
        "AbsoluteCounterPosition": create_state_var("i4", default="2147483647"),
        "TransportState": create_state_var(
            "string",
            allowed=[
                "STOPPED",
                "PLAYING",
                "PAUSED_PLAYBACK",
                "TRANSITIONING",
                "NO_MEDIA_PRESENT",
            ],
            default="NO_MEDIA_PRESENT",
        ),
        "TransportStatus": create_state_var(
            "string", allowed=["OK", "ERROR_OCCURRED"], default="OK"
        ),
        "TransportPlaySpeed": create_state_var("string", allowed=["1"], default="1"),
        "PlaybackStorageMedium": create_state_var("string", default="NETWORK"),
        "RecordStorageMedium": create_state_var(
            "string", allowed=NOT_IMPL, default="NOT_IMPLEMENTED"
        ),
        "RecordMediumWriteStatus": create_state_var(
            "string", allowed=NOT_IMPL, default="NOT_IMPLEMENTED"
        ),
        "PossiblePlaybackStorageMedia": create_state_var("string", default="NETWORK"),
        "PossibleRecordStorageMedia": create_state_var("string", default="NOT_IMPLEMENTED"),
        "PossibleRecordQualityModes": create_state_var("string", default="NOT_IMPLEMENTED"),
        "CurrentPlayMode": create_state_var(
            "string",
            allowed=[
                "NORMAL",
                "REPEAT_ALL",
                "REPEAT_ONE",
                "SHUFFLE",
                "SHUFFLE_REPEAT_ONE",
            ],
            default="NORMAL",
        ),
        "CurrentRecordQualityMode": create_state_var(
            "string", allowed=NOT_IMPL, default="NOT_IMPLEMENTED"
        ),
        "CurrentTransportActions": create_state_var("string", default=""),
        "LastChange": create_event_var("string", default=""),
    }

    @callable_action(
        name="SetAVTransportURI",
        in_args={
            "InstanceID": "A_ARG_TYPE_InstanceID",
            "CurrentURI": "AVTransportURI",
            "CurrentURIMetaData": "AVTransportURIMetaData",
        },
        out_args={},
    )
    async def set_av_transport_uri(
        self, InstanceID: str, CurrentURI: str, CurrentURIMetaData: str
    ) -> dict:
        bridge = bridge_of(self)
        _LOGGER.debug("%s: SetAVTransportURI %s", bridge.name, CurrentURI)
        if bridge.is_group_uri(CurrentURI):
            await bridge.join_uri(CurrentURI)
            return {}
        # Per spec, a new URI while the app's track plays starts right away.
        playing = bridge.in_session() and bridge.transport_state() in ("PLAYING", "TRANSITIONING")
        bridge.load(CurrentURI, CurrentURIMetaData)
        if playing:
            await bridge.play()
        bridge.update()
        return {}

    @callable_action(
        name="SetNextAVTransportURI",
        in_args={
            "InstanceID": "A_ARG_TYPE_InstanceID",
            "NextURI": "NextAVTransportURI",
            "NextURIMetaData": "NextAVTransportURIMetaData",
        },
        out_args={},
    )
    async def set_next_av_transport_uri(
        self, InstanceID: str, NextURI: str, NextURIMetaData: str
    ) -> dict:
        bridge = bridge_of(self)
        _LOGGER.debug("%s: SetNextAVTransportURI %s", bridge.name, NextURI)
        bridge.set_next(NextURI, NextURIMetaData)
        return {}

    @callable_action(
        name="BecomeCoordinatorOfStandaloneGroup",
        in_args={"InstanceID": "A_ARG_TYPE_InstanceID"},
        out_args={},
    )
    async def become_coordinator_of_standalone_group(self, InstanceID: str) -> dict:
        bridge = bridge_of(self)
        _LOGGER.debug("%s: BecomeCoordinatorOfStandaloneGroup", bridge.name)
        await bridge.become_standalone()
        return {}

    @callable_action(
        name="Play",
        in_args={"InstanceID": "A_ARG_TYPE_InstanceID", "Speed": "TransportPlaySpeed"},
        out_args={},
    )
    async def play(self, InstanceID: str, Speed: str) -> dict:
        bridge = bridge_of(self)
        _LOGGER.debug("%s: Play", bridge.name)
        await bridge.play()
        return {}

    @callable_action(name="Pause", in_args={"InstanceID": "A_ARG_TYPE_InstanceID"}, out_args={})
    async def pause(self, InstanceID: str) -> dict:
        bridge = bridge_of(self)
        _LOGGER.debug("%s: Pause", bridge.name)
        await bridge.call(bridge.backend.pause)
        return {}

    @callable_action(name="Stop", in_args={"InstanceID": "A_ARG_TYPE_InstanceID"}, out_args={})
    async def stop(self, InstanceID: str) -> dict:
        bridge = bridge_of(self)
        _LOGGER.debug("%s: Stop", bridge.name)
        await bridge.stop()
        return {}

    @callable_action(name="Next", in_args={"InstanceID": "A_ARG_TYPE_InstanceID"}, out_args={})
    async def next(self, InstanceID: str) -> dict:
        bridge = bridge_of(self)
        _LOGGER.debug("%s: Next", bridge.name)
        await bridge.next_track()
        return {}

    @callable_action(
        name="Previous", in_args={"InstanceID": "A_ARG_TYPE_InstanceID"}, out_args={}
    )
    async def previous(self, InstanceID: str) -> dict:
        bridge = bridge_of(self)
        _LOGGER.debug("%s: Previous", bridge.name)
        await bridge.previous_track()
        return {}

    @callable_action(
        name="Seek",
        in_args={
            "InstanceID": "A_ARG_TYPE_InstanceID",
            "Unit": "A_ARG_TYPE_SeekMode",
            "Target": "A_ARG_TYPE_SeekTarget",
        },
        out_args={},
    )
    async def seek(self, InstanceID: str, Unit: str, Target: str) -> dict:
        if Unit not in ("REL_TIME", "ABS_TIME"):
            raise UpnpActionError(error_code=710, error_desc="Seek mode not supported")
        bridge = bridge_of(self)
        _LOGGER.debug("%s: Seek %s", bridge.name, Target)
        await bridge.call(bridge.backend.seek, parse_time(Target))
        return {}

    @callable_action(
        name="GetTransportInfo",
        in_args={"InstanceID": "A_ARG_TYPE_InstanceID"},
        out_args={
            "CurrentTransportState": "TransportState",
            "CurrentTransportStatus": "TransportStatus",
            "CurrentSpeed": "TransportPlaySpeed",
        },
    )
    async def get_transport_info(self, InstanceID: str) -> dict:
        return {
            "CurrentTransportState": bridge_of(self).transport_state(),
            "CurrentTransportStatus": "OK",
            "CurrentSpeed": "1",
        }

    @callable_action(
        name="GetPositionInfo",
        in_args={"InstanceID": "A_ARG_TYPE_InstanceID"},
        out_args={
            "Track": "CurrentTrack",
            "TrackDuration": "CurrentTrackDuration",
            "TrackMetaData": "CurrentTrackMetaData",
            "TrackURI": "CurrentTrackURI",
            "RelTime": "RelativeTimePosition",
            "AbsTime": "AbsoluteTimePosition",
            "RelCount": "RelativeCounterPosition",
            "AbsCount": "AbsoluteCounterPosition",
        },
    )
    async def get_position_info(self, InstanceID: str) -> dict:
        bridge = bridge_of(self)
        sink = bridge.sink()
        uri, metadata, duration = bridge.current()
        raw_position = sink.current_position() if sink and uri and not bridge.starting() else 0
        if abs(raw_position - bridge._last_pos_log) >= 5 or not uri:
            bridge._last_pos_log = raw_position
            _LOGGER.debug(
                "%s: GetPositionInfo %.2fs (sink=%s @ %s state=%s uri=%s starting=%s)",
                bridge.name,
                raw_position,
                sink.position if sink else None,
                sink.position_updated if sink else None,
                sink.state if sink else None,
                bool(uri),
                bridge.starting(),
            )
        position = fmt_time(raw_position)
        return {
            "Track": 1 if uri else 0,
            "TrackDuration": fmt_time(duration),
            "TrackMetaData": metadata,
            "TrackURI": uri,
            "RelTime": position,
            "AbsTime": position,
            "RelCount": 2147483647,
            "AbsCount": 2147483647,
        }

    @callable_action(
        name="GetMediaInfo",
        in_args={"InstanceID": "A_ARG_TYPE_InstanceID"},
        out_args={
            "NrTracks": "NumberOfTracks",
            "MediaDuration": "CurrentMediaDuration",
            "CurrentURI": "AVTransportURI",
            "CurrentURIMetaData": "AVTransportURIMetaData",
            "NextURI": "NextAVTransportURI",
            "NextURIMetaData": "NextAVTransportURIMetaData",
            "PlayMedium": "PlaybackStorageMedium",
            "RecordMedium": "RecordStorageMedium",
            "WriteStatus": "RecordMediumWriteStatus",
        },
    )
    async def get_media_info(self, InstanceID: str) -> dict:
        bridge = bridge_of(self)
        uri, metadata, duration = bridge.current()
        return {
            "NrTracks": 1 if uri else 0,
            "MediaDuration": fmt_time(duration),
            "CurrentURI": uri,
            "CurrentURIMetaData": metadata,
            "NextURI": bridge.next_uri,
            "NextURIMetaData": bridge.next_metadata,
            "PlayMedium": "NETWORK",
            "RecordMedium": "NOT_IMPLEMENTED",
            "WriteStatus": "NOT_IMPLEMENTED",
        }

    @callable_action(
        name="GetDeviceCapabilities",
        in_args={"InstanceID": "A_ARG_TYPE_InstanceID"},
        out_args={
            "PlayMedia": "PossiblePlaybackStorageMedia",
            "RecMedia": "PossibleRecordStorageMedia",
            "RecQualityModes": "PossibleRecordQualityModes",
        },
    )
    async def get_device_capabilities(self, InstanceID: str) -> dict:
        return {
            "PlayMedia": "NETWORK",
            "RecMedia": "NOT_IMPLEMENTED",
            "RecQualityModes": "NOT_IMPLEMENTED",
        }

    @callable_action(
        name="GetTransportSettings",
        in_args={"InstanceID": "A_ARG_TYPE_InstanceID"},
        out_args={
            "PlayMode": "CurrentPlayMode",
            "RecQualityMode": "CurrentRecordQualityMode",
        },
    )
    async def get_transport_settings(self, InstanceID: str) -> dict:
        return {"PlayMode": "NORMAL", "RecQualityMode": "NOT_IMPLEMENTED"}

    @callable_action(
        name="SetPlayMode",
        in_args={"InstanceID": "A_ARG_TYPE_InstanceID", "NewPlayMode": "CurrentPlayMode"},
        out_args={},
    )
    async def set_play_mode(self, InstanceID: str, NewPlayMode: str) -> dict:
        return {}

    @callable_action(
        name="GetCurrentTransportActions",
        in_args={"InstanceID": "A_ARG_TYPE_InstanceID"},
        out_args={"Actions": "CurrentTransportActions"},
    )
    async def get_current_transport_actions(self, InstanceID: str) -> dict:
        return {"Actions": "Play,Pause,Stop,Seek,Next,Previous"}


class RenderingControlService(UpnpServerService):
    """RenderingControl:1 (per-speaker volume and mute)."""

    SERVICE_DEFINITION = service_info(
        "RenderingControl", RC_TYPE, "MediaRenderer/RenderingControl", "RenderingControl"
    )
    STATE_VARIABLE_DEFINITIONS = {
        "A_ARG_TYPE_InstanceID": create_state_var("string", default="0"),
        "A_ARG_TYPE_Channel": create_state_var("string", allowed=["Master", "LF", "RF"]),
        "A_ARG_TYPE_PresetName": create_state_var("string", allowed=["FactoryDefaults"]),
        "PresetNameList": create_state_var("string", default="FactoryDefaults"),
        "Volume": create_state_var(
            "ui2", allowed_range={"min": "0", "max": "100", "step": "1"}, default="0"
        ),
        "Mute": create_state_var("boolean", default="0"),
        "LastChange": create_event_var("string", default=""),
    }

    @callable_action(
        name="GetVolume",
        in_args={"InstanceID": "A_ARG_TYPE_InstanceID", "Channel": "A_ARG_TYPE_Channel"},
        out_args={"CurrentVolume": "Volume"},
    )
    async def get_volume(self, InstanceID: str, Channel: str) -> dict:
        sink = bridge_of(self).sink()
        return {"CurrentVolume": max(0, min(100, sink.volume)) if sink else 0}

    @callable_action(
        name="SetVolume",
        in_args={
            "InstanceID": "A_ARG_TYPE_InstanceID",
            "Channel": "A_ARG_TYPE_Channel",
            "DesiredVolume": "Volume",
        },
        out_args={},
    )
    async def set_volume(self, InstanceID: str, Channel: str, DesiredVolume: int) -> dict:
        bridge = bridge_of(self)
        _LOGGER.debug("%s: SetVolume %s", bridge.name, DesiredVolume)
        await bridge.call(bridge.backend.set_volume, DesiredVolume)
        return {}

    @callable_action(
        name="GetMute",
        in_args={"InstanceID": "A_ARG_TYPE_InstanceID", "Channel": "A_ARG_TYPE_Channel"},
        out_args={"CurrentMute": "Mute"},
    )
    async def get_mute(self, InstanceID: str, Channel: str) -> dict:
        sink = bridge_of(self).sink()
        return {"CurrentMute": bool(sink and sink.muted)}

    @callable_action(
        name="SetMute",
        in_args={
            "InstanceID": "A_ARG_TYPE_InstanceID",
            "Channel": "A_ARG_TYPE_Channel",
            "DesiredMute": "Mute",
        },
        out_args={},
    )
    async def set_mute(self, InstanceID: str, Channel: str, DesiredMute: bool) -> dict:
        bridge = bridge_of(self)
        _LOGGER.debug("%s: SetMute %s", bridge.name, DesiredMute)
        await bridge.call(bridge.backend.set_mute, DesiredMute)
        return {}

    @callable_action(
        name="ListPresets",
        in_args={"InstanceID": "A_ARG_TYPE_InstanceID"},
        out_args={"CurrentPresetNameList": "PresetNameList"},
    )
    async def list_presets(self, InstanceID: str) -> dict:
        return {"CurrentPresetNameList": "FactoryDefaults"}

    @callable_action(
        name="SelectPreset",
        in_args={
            "InstanceID": "A_ARG_TYPE_InstanceID",
            "PresetName": "A_ARG_TYPE_PresetName",
        },
        out_args={},
    )
    async def select_preset(self, InstanceID: str, PresetName: str) -> dict:
        return {}


class ConnectionManagerService(UpnpServerService):
    """ConnectionManager:1."""

    SERVICE_DEFINITION = service_info(
        "ConnectionManager", CM_TYPE, "MediaRenderer/ConnectionManager", "ConnectionManager"
    )
    STATE_VARIABLE_DEFINITIONS = {
        "SourceProtocolInfo": create_event_var("string", default=""),
        "SinkProtocolInfo": create_event_var("string", default=SINK_PROTOCOL_INFO),
        "CurrentConnectionIDs": create_event_var("string", default="0"),
        "A_ARG_TYPE_ConnectionStatus": create_state_var(
            "string",
            allowed=[
                "OK",
                "ContentFormatMismatch",
                "InsufficientBandwidth",
                "UnreliableChannel",
                "Unknown",
            ],
        ),
        "A_ARG_TYPE_ConnectionManager": create_state_var("string"),
        "A_ARG_TYPE_Direction": create_state_var("string", allowed=["Input", "Output"]),
        "A_ARG_TYPE_ProtocolInfo": create_state_var("string"),
        "A_ARG_TYPE_ConnectionID": create_state_var("i4"),
        "A_ARG_TYPE_AVTransportID": create_state_var("i4"),
        "A_ARG_TYPE_RcsID": create_state_var("i4"),
    }

    @callable_action(
        name="GetProtocolInfo",
        in_args={},
        out_args={"Source": "SourceProtocolInfo", "Sink": "SinkProtocolInfo"},
    )
    async def get_protocol_info(self) -> dict:
        return {"Source": "", "Sink": SINK_PROTOCOL_INFO}

    @callable_action(
        name="GetCurrentConnectionIDs",
        in_args={},
        out_args={"ConnectionIDs": "CurrentConnectionIDs"},
    )
    async def get_current_connection_ids(self) -> dict:
        return {"ConnectionIDs": "0"}

    @callable_action(
        name="GetCurrentConnectionInfo",
        in_args={"ConnectionID": "A_ARG_TYPE_ConnectionID"},
        out_args={
            "RcsID": "A_ARG_TYPE_RcsID",
            "AVTransportID": "A_ARG_TYPE_AVTransportID",
            "ProtocolInfo": "A_ARG_TYPE_ProtocolInfo",
            "PeerConnectionManager": "A_ARG_TYPE_ConnectionManager",
            "PeerConnectionID": "A_ARG_TYPE_ConnectionID",
            "Direction": "A_ARG_TYPE_Direction",
            "Status": "A_ARG_TYPE_ConnectionStatus",
        },
    )
    async def get_current_connection_info(self, ConnectionID: int) -> dict:
        return {
            "RcsID": 0,
            "AVTransportID": 0,
            "ProtocolInfo": "",
            "PeerConnectionManager": "",
            "PeerConnectionID": -1,
            "Direction": "Input",
            "Status": "OK",
        }


class GroupRenderingControlService(UpnpServerService):
    """GroupRenderingControl:1 (volume/mute for the whole Sonos group)."""

    SERVICE_DEFINITION = service_info(
        "GroupRenderingControl",
        GRC_TYPE,
        "MediaRenderer/GroupRenderingControl",
        "GroupRenderingControl",
    )
    STATE_VARIABLE_DEFINITIONS = {
        "A_ARG_TYPE_InstanceID": create_state_var("string", default="0"),
        "A_ARG_TYPE_Adjustment": create_state_var("string", default="0"),
        "GroupVolume": create_event_var(
            "ui2", allowed_range={"min": "0", "max": "100", "step": "1"}, default="0"
        ),
        "GroupMute": create_event_var("boolean", default="0"),
        "GroupVolumeChangeable": create_event_var("boolean", default="1"),
    }

    @callable_action(
        name="GetGroupVolume",
        in_args={"InstanceID": "A_ARG_TYPE_InstanceID"},
        out_args={"CurrentVolume": "GroupVolume"},
    )
    async def get_group_volume(self, InstanceID: str) -> dict:
        sink = bridge_of(self).group_sink()
        if sink is None:
            return {"CurrentVolume": 0}
        volume = sink.group_volume if sink.group_volume is not None else sink.volume
        return {"CurrentVolume": max(0, min(100, volume or 0))}

    @callable_action(
        name="SetGroupVolume",
        in_args={
            "InstanceID": "A_ARG_TYPE_InstanceID",
            "DesiredVolume": "GroupVolume",
        },
        out_args={},
    )
    async def set_group_volume(self, InstanceID: str, DesiredVolume: int) -> dict:
        bridge = bridge_of(self)
        _LOGGER.debug("%s: SetGroupVolume %s", bridge.name, DesiredVolume)
        await bridge.call_group(bridge.backend.set_group_volume, DesiredVolume)
        return {}

    @callable_action(
        name="GetGroupMute",
        in_args={"InstanceID": "A_ARG_TYPE_InstanceID"},
        out_args={"CurrentMute": "GroupMute"},
    )
    async def get_group_mute(self, InstanceID: str) -> dict:
        sink = bridge_of(self).group_sink()
        if sink is None:
            return {"CurrentMute": False}
        muted = sink.group_volume_muted
        return {"CurrentMute": bool(muted if muted is not None else sink.muted)}

    @callable_action(
        name="SetGroupMute",
        in_args={
            "InstanceID": "A_ARG_TYPE_InstanceID",
            "DesiredMute": "GroupMute",
        },
        out_args={},
    )
    async def set_group_mute(self, InstanceID: str, DesiredMute: bool) -> dict:
        bridge = bridge_of(self)
        _LOGGER.debug("%s: SetGroupMute %s", bridge.name, DesiredMute)
        await bridge.call_group(bridge.backend.set_group_mute, DesiredMute)
        return {}

    @callable_action(
        name="SetRelativeGroupVolume",
        in_args={
            "InstanceID": "A_ARG_TYPE_InstanceID",
            "Adjustment": "A_ARG_TYPE_Adjustment",
        },
        out_args={"NewVolume": "GroupVolume"},
    )
    async def set_relative_group_volume(self, InstanceID: str, Adjustment: str) -> dict:
        bridge = bridge_of(self)
        sink = bridge.group_sink()
        current = 0
        if sink is not None:
            current = (
                sink.group_volume if sink.group_volume is not None else sink.volume
            ) or 0
        try:
            adjustment = int(Adjustment or 0)
        except ValueError:
            adjustment = 0
        new_volume = max(0, min(100, current + adjustment))
        await bridge.call_group(bridge.backend.set_group_volume, new_volume)
        return {"NewVolume": new_volume}

    @callable_action(
        name="SnapshotGroupVolume",
        in_args={"InstanceID": "A_ARG_TYPE_InstanceID"},
        out_args={},
    )
    async def snapshot_group_volume(self, InstanceID: str) -> dict:
        return {}
