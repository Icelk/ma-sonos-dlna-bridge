# Music Assistant Sonos/DLNA Bridge

> I want to be transparent & say all of the code is written by AI, I have however tested
> it & personally trust it enough to use it without isolation or other security measures.

A standalone service that exposes every [Music Assistant](https://music-assistant.io/)
player/group as a **Sonos-style UPnP device**, so DLNA controllers such as
**Symfonium** can cast to Music Assistant and drive Music Assistant's sync groups
from Symfonium's Sonos grouping UI.

No Home Assistant required: it talks directly to Music Assistant over its
WebSocket API (`music-assistant-client`) with a long-lived token.

If you have DLNA players in Music Assistant, this might cause trouble since it creates
DLNA players. I have not tried but simply disabling them should be enough.

Disable autoplay since that works badly with our handling of next track.

## What it does

- Creates one virtual device per Music Assistant player (including MA group players),
  named with `NAME_TEMPLATE` (default `{name} (MA)`).
- Each device is a Sonos `ZonePlayer:1` with embedded `MediaRenderer:1`:
  - `ZoneGroupTopology` (`GetZoneGroupState`, topology events) derived from MA's
    `group_members` / `synced_to` / `active_group` state.
  - `GroupManagement` (`AddMember`, `RemoveMember`) -> MA
    `players/cmd/group` / `players/cmd/ungroup`.
  - `AVTransport` `x-rincon:` / `x-rincon-queue:` and
    `BecomeCoordinatorOfStandaloneGroup` -> MA group/ungroup.
  - `AVTransport` playback -> MA `player_queues/play_media` (queue replaced).
    DIDL-Lite title/artist/album/`albumArtURI` from Symfonium are forwarded as a
    MA Track payload so the album cover shows in MA (MA fetches the artwork URL).
  - `RenderingControl` per-speaker volume/mute -> MA player volume/mute.
  - `GroupRenderingControl` group volume/mute -> MA `group_volume` commands.
  - `DeviceProperties` zone name/info.
- SSDP advertises the Sonos device type plus Sonos-flavoured headers
  (`X-RINCON-HOUSEHOLD`, `X-RINCON-BOOTSEQ`, `X-RINCON-VARIANT`, Sonos `SERVER`).
- `MIMIC_SONOS=false` turns it into plain DLNA `MediaRenderer:1` devices
  (manufacturer `MA DLNA Bridge`) without Sonos grouping services.

Music Assistant does the actual audio sync (AirPlay/Sendspin/Sonos groups). This
bridge only translates control/grouping; it never carries audio.

## Quick start (Docker)

1. In Music Assistant create a long-lived token: **Settings → Profile →
   Long-lived access tokens**.
2. Edit `docker-compose.yml` with your `MA_URL` and `MA_TOKEN`, then:

```sh
docker compose up -d --build
```

Use **host networking** (`network_mode: host`): SSDP is multicast UDP 1900 and
each renderer uses an OS-assigned TCP port advertised in its SSDP `LOCATION`.

### Without Docker

```sh
cp .env.example .env    # fill in MA_URL and MA_TOKEN
uv sync
uv run -m bridge
```

`.env` is loaded automatically from the current directory or project root;
existing environment variables take precedence. Requires Python 3.13+.

## Configuration

Copy `.env.example` to `.env` for local runs (`uv run`); Docker Compose also
reads the same `.env` for `${VAR}` substitution. Real environment variables win.

| Env var | Default | Description |
|---|---|---|
| `MA_URL` | auto (mDNS) | Music Assistant URL, e.g. `http://192.168.1.10:8095`. Set this if mDNS discovery fails. |
| `MA_TOKEN` | — | Required long-lived Music Assistant token. |
| `NAME_TEMPLATE` | `{name} (MA)` | Device name; `{name}` is the MA player name. |
| `INCLUDE_PLAYERS` | empty | Comma-separated player names/IDs to expose (empty = all). |
| `EXCLUDE_PLAYERS` | empty | Comma-separated player names/IDs to hide. |
| `MIMIC_SONOS` | `true` | `true` = Sonos ZonePlayer mimic with grouping; `false` = plain DLNA renderer. |
| `HOST` | auto | IP to advertise on (defaults to LAN interface used for SSDP). |
| `LOG_LEVEL` | `info` | `debug` logs all DLNA SOAP/commands. |

## Expected setup notes

- **One path per real Sonos in MA**: pick either MA's Sonos provider, or the
  AirPlay/Sendspin bridge wrapping Sonos — not both, or you get duplicate MA players.
- **Keep real Sonos out of Symfonium** (VLAN/firewall or Symfonium filtering) and
  hide/filter the fake players from MA's DLNA provider if MA discovers them (their
  RINCON UDNs are ignored by the bridge as loops; MA's DLNA provider also skips
  `rincon` UDNs in current versions).
- **MA group players + members**: MA group players appear as their own fake Sonos
  device and their members also appear; topology groups them together. Dynamic
  join/leave from Symfonium works only where MA allows dynamic group members.
- **Symfonium queue**: `SetNextAVTransportURI` is stored and auto-played when MA
  returns to idle, so gapless-style next-track casting works on a best-effort basis.
- **Format issues**: Symfonium's UPnP casting uses the advertised
  `SinkProtocolInfo`; FLAC/MP3/WAV/AAC/OGG are advertised. If a format fails, use
  Symfonium's transcode/renderer settings.

## Demo without Music Assistant

Run fake players (and optionally play cast URLs on your own machine via `mpv`/`ffplay`)
to test Sonos discovery/grouping with Symfonium:

```sh
uv run python scripts/demo.py                 # fake 4 players
DEMO_LOG_SOAP=1 uv run python scripts/demo.py # also log SOAP actions
```

The demo starts with `Living Room` + `Kitchen` grouped, plus `Office` and `Receiver AUX-2`.
Stop it with Ctrl-C.

## Architecture

```
Symfonium ──SSDP/UPnP/SOAP/GENA──► virtual Sonos device per MA player
                                         │
                                         ▼
                           Music Assistant WebSocket API
                         (players, groups, queues, playback)
                                         │
                                         ▼
                MA providers: Sonos / AirPlay / Sendspin / AUX-2 ...
```

## Credits / license

Renderer/backend code adapted from
[ma-dlna-renderer](https://github.com/peter--s/ma-dlna-renderer) (MIT).
This project is MIT licensed; see `LICENSE`.
