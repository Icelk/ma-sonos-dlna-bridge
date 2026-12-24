"""Environment-based configuration, version and utilities."""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from pathlib import Path

import aiohttp

_LOGGER = logging.getLogger(__name__)

VERSION = "0.1.0"


def _load_dotenv() -> None:
    """Load .env from cwd or the project root without overriding real env vars."""
    candidates = [Path.cwd() / ".env", Path(__file__).resolve().parent.parent / ".env"]
    seen: set[Path] = set()
    for path in candidates:
        try:
            path = path.resolve()
        except OSError:
            continue
        if path in seen or not path.is_file():
            continue
        seen.add(path)
        try:
            lines = path.read_text().splitlines()
        except OSError as err:
            _LOGGER.debug("Could not read %s: %s", path, err)
            continue
        for raw_line in lines:
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("export "):
                line = line.removeprefix("export ").strip()
            if "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
                value = value[1:-1]
            elif " #" in value:
                value = value.split(" #", 1)[0].rstrip()
            if key and key not in os.environ:
                os.environ[key] = value


def _list_env(name: str) -> list[str]:
    return [item.strip() for item in os.getenv(name, "").split(",") if item.strip()]


@dataclass
class Settings:
    """Parsed environment configuration."""

    name_template: str = "{name} (MA)"
    include_players: list[str] = field(default_factory=list)
    exclude_players: list[str] = field(default_factory=list)
    ma_url: str | None = None
    ma_token: str | None = None
    log_level: str = "info"
    mimic_sonos: bool = True
    host: str | None = None

    @classmethod
    def load(cls) -> Settings:
        """Read settings from environment variables (and .env if present)."""
        _load_dotenv()
        return cls(
            name_template=os.getenv("NAME_TEMPLATE") or cls.name_template,
            include_players=_list_env("INCLUDE_PLAYERS"),
            exclude_players=_list_env("EXCLUDE_PLAYERS"),
            ma_url=(os.getenv("MA_URL") or "").strip().rstrip("/") or None,
            ma_token=(os.getenv("MA_TOKEN") or "").strip() or None,
            log_level=(os.getenv("LOG_LEVEL") or cls.log_level).lower(),
            mimic_sonos=os.getenv("MIMIC_SONOS", "true").lower() not in ("0", "false", "no"),
            host=(os.getenv("HOST") or "").strip() or None,
        )

    def wants(self, player_id: str, name: str) -> bool:
        """Return True if a renderer should be created for this player."""
        keys = {player_id.lower(), name.lower()}
        if self.include_players and not keys & {p.lower() for p in self.include_players}:
            return False
        return not keys & {p.lower() for p in self.exclude_players}


async def get_version(session: aiohttp.ClientSession) -> str:
    """Return the bridge version."""
    return VERSION
