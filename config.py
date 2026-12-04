"""Runtime configuration, read once from environment variables."""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Mapping, Optional


class ConfigError(RuntimeError):
    """A required setting is missing or malformed."""


REQUIRED = ("API_ID", "API_HASH", "BOT_TOKEN", "OWNER_ID", "MONGO_URI")


def _number(env: Mapping[str, str], key: str, default, cast=float, minimum=None):
    raw = (env.get(key) or "").strip()
    if not raw:
        return default
    try:
        value = cast(raw)
    except ValueError as exc:
        raise ConfigError(f"{key} must be a number, got {raw!r}") from exc
    if minimum is not None and value < minimum:
        raise ConfigError(f"{key} must be at least {minimum}")
    return value


@dataclass(frozen=True)
class Settings:
    api_id: int
    api_hash: str
    bot_token: str
    owner_id: int
    mongo_uri: str
    db_name: str = "protection_bot"
    timezone: str = "Asia/Kolkata"
    log_level: str = "INFO"
    view_log_retention_days: int = 365
    order_quiet_seconds: float = 8.0
    order_max_hold_seconds: float = 90.0
    catchup_interval_seconds: float = 60.0
    warn_after_taps: int = 5
    backup_channel_id: Optional[int] = None
    backup_every_hours: float = 6.0
    brand: str = "TAUFEEQUE ♥"

    @classmethod
    def from_env(cls, env: Optional[Mapping[str, str]] = None) -> "Settings":
        env = os.environ if env is None else env
        missing = [key for key in REQUIRED if not (env.get(key) or "").strip()]
        if missing:
            raise ConfigError("Missing required environment variables: " + ", ".join(missing))
        backup = (env.get("BACKUP_CHANNEL_ID") or "").strip()
        return cls(
            api_id=_number(env, "API_ID", 0, int, 1),
            api_hash=env["API_HASH"].strip(),
            bot_token=env["BOT_TOKEN"].strip(),
            owner_id=_number(env, "OWNER_ID", 0, int, 1),
            mongo_uri=env["MONGO_URI"].strip(),
            db_name=(env.get("DB_NAME") or "protection_bot").strip(),
            timezone=(env.get("TIMEZONE") or "Asia/Kolkata").strip(),
            log_level=(env.get("LOG_LEVEL") or "INFO").strip().upper(),
            view_log_retention_days=_number(env, "VIEW_LOG_RETENTION_DAYS", 365, int, 1),
            order_quiet_seconds=_number(env, "ORDER_QUIET_SECONDS", 8.0, float, 0),
            order_max_hold_seconds=_number(env, "ORDER_MAX_HOLD_SECONDS", 90.0, float, 1),
            catchup_interval_seconds=_number(env, "CATCHUP_INTERVAL_SECONDS", 60.0, float, 10),
            warn_after_taps=_number(env, "WARN_AFTER_TAPS", 5, int, 1),
            backup_channel_id=int(backup) if backup else None,
            backup_every_hours=_number(env, "BACKUP_EVERY_HOURS", 6.0, float, 1),
            brand=(env.get("BRAND_NAME") if env.get("BRAND_NAME") is not None else "TAUFEEQUE ♥").strip(),
        )
