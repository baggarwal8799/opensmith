"""Settings, read from environment variables.

Only two are required: where Flagsmith is, and one or more server-side keys.

======================================  ==========================================
Variable                                Meaning
======================================  ==========================================
``FLAGSMITH_API_URL``                   Flagsmith API base, e.g.
                                        ``http://flagsmith:8000/api/v1/``
``OPENSMITH_SERVER_KEYS``               Comma-separated Flagsmith server-side
                                        environment keys (``ser.…``). One per
                                        environment OpenSmith serves.
``OPENSMITH_REFRESH_SECONDS``           How often to re-fetch each environment
                                        document (default 10).
``OPENSMITH_EVENTS_FLUSH_SECONDS``      How often buffered experiment events are
                                        sent to Flagsmith (default 2).
``OPENSMITH_EVENTS_API_URL``            Where events go. Defaults to the API
                                        root of ``FLAGSMITH_API_URL``.
``OPENSMITH_EXPOSE_ON_BULK``            Record exposures from bulk evaluation
                                        too (default true). See the README.
``OPENSMITH_EXPOSURE_WINDOW_SECONDS``   Send the same exposure (identity, flag,
                                        variant) at most once per this many
                                        seconds (default 300; 0 sends all).
``OPENSMITH_MAX_STALENESS_SECONDS``     Answer 503 when the environment document
                                        is older than this (default 0: no limit).
``OPENSMITH_ENABLE_ANALYTICS``          Send flag usage counts to Flagsmith
                                        (default true).
``OPENSMITH_ALLOW_ORIGINS``             CORS origins for browser apps, comma
                                        separated (default ``*``).
``OPENSMITH_HOST`` / ``OPENSMITH_PORT`` Where to listen (default 0.0.0.0:8080).
======================================  ==========================================
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field


def _bool(raw: str | None, default: bool) -> bool:
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _list(raw: str | None) -> list[str]:
    return [part.strip() for part in (raw or "").split(",") if part.strip()]


def _positive(env: Mapping[str, str], name: str, default: str) -> float:
    """A number of seconds that must be above zero (zero would make the SDK poll in a tight loop)."""
    raw = env.get(name, "").strip() or default
    try:
        value = float(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be a number of seconds, not {raw!r}") from exc
    if not value > 0 or value == float("inf"):
        raise ValueError(f"{name} must be more than 0 seconds, not {raw!r}")
    return value


def _non_negative(env: Mapping[str, str], name: str, default: str) -> float:
    """A number of seconds that may be zero (meaning "off"), but not negative."""
    raw = env.get(name, "").strip() or default
    try:
        value = float(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be a number of seconds, not {raw!r}") from exc
    if not 0 <= value < float("inf"):
        raise ValueError(f"{name} must be 0 or more seconds, not {raw!r}")
    return value


def _with_slash(url: str) -> str:
    return url if url.endswith("/") else url + "/"


def events_root_from_api_url(api_url: str) -> str:
    """The Flagsmith SDK posts events to ``<root>v1/events``.

    For a self-hosted API at ``http://host/api/v1/`` the root is
    ``http://host/api/``.
    """
    url = _with_slash(api_url)
    if url.endswith("/v1/"):
        return url[: -len("v1/")]
    return url


@dataclass(frozen=True)
class Settings:
    api_url: str
    server_keys: list[str]
    refresh_seconds: float = 10.0
    events_flush_seconds: float = 2.0
    events_api_url: str = ""
    expose_on_bulk: bool = True
    exposure_window_seconds: float = 300.0
    max_staleness_seconds: float = 0.0
    enable_analytics: bool = True
    allow_origins: list[str] = field(default_factory=lambda: ["*"])
    host: str = "0.0.0.0"
    port: int = 8080

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        env = os.environ if env is None else env
        api_url = env.get("FLAGSMITH_API_URL", "").strip()
        if not api_url:
            raise ValueError("FLAGSMITH_API_URL is required, e.g. http://localhost:8000/api/v1/")
        server_keys = _list(env.get("OPENSMITH_SERVER_KEYS"))
        if not server_keys:
            raise ValueError("OPENSMITH_SERVER_KEYS needs at least one Flagsmith server-side key")
        for key in server_keys:
            if not key.startswith("ser."):
                raise ValueError(
                    "OPENSMITH_SERVER_KEYS must hold server-side keys (they start with 'ser.'); "
                    "create one in Flagsmith under Environment settings > Keys"
                )
        api_url = _with_slash(api_url)
        refresh_seconds = _positive(env, "OPENSMITH_REFRESH_SECONDS", "10")
        flush_seconds = _positive(env, "OPENSMITH_EVENTS_FLUSH_SECONDS", "2")
        return cls(
            api_url=api_url,
            server_keys=server_keys,
            refresh_seconds=refresh_seconds,
            events_flush_seconds=flush_seconds,
            # Same form as FLAGSMITH_API_URL (…/api/v1/) is accepted: the SDK adds "v1/events" itself.
            events_api_url=events_root_from_api_url(env.get("OPENSMITH_EVENTS_API_URL", "").strip() or api_url),
            expose_on_bulk=_bool(env.get("OPENSMITH_EXPOSE_ON_BULK"), True),
            exposure_window_seconds=_non_negative(env, "OPENSMITH_EXPOSURE_WINDOW_SECONDS", "300"),
            max_staleness_seconds=_non_negative(env, "OPENSMITH_MAX_STALENESS_SECONDS", "0"),
            enable_analytics=_bool(env.get("OPENSMITH_ENABLE_ANALYTICS"), True),
            allow_origins=_list(env.get("OPENSMITH_ALLOW_ORIGINS")) or ["*"],
            host=env.get("OPENSMITH_HOST", "0.0.0.0"),
            port=int(env.get("OPENSMITH_PORT", "").strip() or "8080"),
        )
