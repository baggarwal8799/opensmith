"""Where flags come from: one Flagsmith environment per server-side key.

OpenSmith does not re-implement Flagsmith's targeting rules. Each environment is
served by the official Flagsmith Python SDK in **local evaluation** mode:

* the SDK downloads the environment document (all flags, segments and
  overrides) and refreshes it every few seconds;
* every evaluation runs Flagsmith's own flag engine in memory, so results are
  the same as Flagsmith's and no network call is made per request;
* the SDK's event processor batches experiment exposures and conversions and
  sends them to Flagsmith's events API.

The rest of OpenSmith only sees the small ``FlagSource`` interface below, which
is what the tests replace with a fake.
"""

from __future__ import annotations

import hmac
import logging
import time
from dataclasses import dataclass
from typing import Any, Protocol

import httpx
from flagsmith import Flagsmith
from flagsmith.analytics import EventProcessorConfig
from flagsmith.exceptions import FlagsmithFeatureDoesNotExistError
from flagsmith.models import Flag, Flags

from opensmith.config import Settings
from opensmith.mapping import ClientAccess, FlagView, SubjectContext, TraitValue

logger = logging.getLogger(__name__)


class FlagSource(Protocol):
    """What OpenSmith needs from one Flagsmith environment."""

    @property
    def info(self) -> EnvironmentInfo: ...

    def ready(self) -> bool:
        """Whether the environment document is loaded, so flags can be evaluated locally."""

    def access(self) -> ClientAccess:
        """The environment's settings for what SDK callers may see (from the environment document)."""

    def get_flag(self, subject: SubjectContext, name: str) -> FlagView | None:
        """One flag for a subject, or ``None`` if the flag does not exist."""

    def all_flags(self, subject: SubjectContext) -> list[FlagView]:
        """Every flag in the environment, evaluated for a subject."""

    def track_exposure(self, subject: SubjectContext, flag: FlagView) -> None:
        """Record that ``subject`` was served ``flag``'s variant in its experiment."""

    def track_event(
        self,
        event: str,
        identifier: str,
        value: str | int | float | bool | None,
        traits: dict[str, TraitValue],
        metadata: dict[str, Any] | None,
    ) -> None:
        """Record a conversion (or any custom) event for an experiment metric."""

    def close(self) -> None:
        """Send buffered events and stop background work."""


@dataclass(frozen=True)
class EnvironmentInfo:
    """Names an environment and the keys a caller may present for it."""

    name: str
    client_key: str
    server_key: str

    def accepts(self, presented_key: str) -> bool:
        return _same(presented_key, self.client_key) or self.is_server_key(presented_key)

    def is_server_key(self, presented_key: str) -> bool:
        """A server app may present the server-side key; it then sees what a Flagsmith server SDK sees."""
        return _same(presented_key, self.server_key)


def _same(presented: str, expected: str) -> bool:
    """Constant-time comparison, so response times don't reveal how much of a key matched."""
    return hmac.compare_digest(presented.encode(), expected.encode())


def fetch_environment_info(settings: Settings, server_key: str) -> EnvironmentInfo:
    """Read the environment's name and public (client-side) key from Flagsmith.

    Apps send the public key, never the server-side key, so it is safe to use
    from a browser. This call also fails early, with a clear message, when a
    configured key is wrong.
    """
    url = settings.api_url + "environment-document/"
    response = httpx.get(url, headers={"X-Environment-Key": server_key}, timeout=10)
    if response.status_code in (401, 403):
        raise RuntimeError(f"Flagsmith rejected server key {server_key[:8]}…: check OPENSMITH_SERVER_KEYS")
    response.raise_for_status()
    try:
        document = response.json()
        client_key = str(document["api_key"])
    except (ValueError, KeyError, TypeError) as exc:
        raise RuntimeError(
            f"{url} did not return a Flagsmith environment document; check that FLAGSMITH_API_URL ends in /api/v1/"
        ) from exc
    return EnvironmentInfo(
        name=str(document.get("name") or "environment"),
        client_key=client_key,
        server_key=server_key,
    )


def flag_view(flag: Flag) -> FlagView:
    """Convert a Flagsmith SDK ``Flag`` into OpenSmith's ``FlagView``."""
    experiment = flag.experiment
    return FlagView(
        name=flag.feature_name,
        enabled=bool(flag.enabled),
        value=flag.value,
        feature_id=flag.feature_id,
        variant=flag.variant,
        reason=flag.reason,
        experiment_id=experiment.id if experiment else None,
        experiment_name=experiment.name if experiment else None,
        in_experiment=bool(experiment and experiment.in_experiment),
    )


class _AccessAwareFlagsmith(Flagsmith):
    """The Flagsmith SDK, keeping the access settings of each environment document it downloads.

    The SDK turns the document into an evaluation context and drops the settings that
    say what client-side callers may see, so they are read here, from the same download.
    """

    client_access: ClientAccess = ClientAccess()
    document_at: float | None = None  # time.monotonic() of the last good environment document
    key_rejected: bool = False  # Flagsmith answered 401/403 for the document: the server key was revoked

    def _get_json_response(self, url: str, method: str, body: Any = None) -> Any:
        is_document = url == getattr(self, "environment_url", None)
        try:
            data = super()._get_json_response(url, method, body)
        except Exception as exc:
            response = getattr(exc.__cause__, "response", None)
            if is_document and getattr(response, "status_code", None) in (401, 403):
                logger.error("Flagsmith rejected the server-side key; this environment is unavailable until restart")
                self.key_rejected = True
            raise
        if is_document and isinstance(data, dict):
            self.client_access = ClientAccess.from_document(data)
            self.document_at = time.monotonic()
        return data


class FlagsmithSource:
    """A ``FlagSource`` backed by the Flagsmith Python SDK (local evaluation)."""

    def __init__(self, settings: Settings, info: EnvironmentInfo, client: Flagsmith | None = None):
        self._info = info
        self._max_staleness = settings.max_staleness_seconds
        self._client = client or _AccessAwareFlagsmith(
            environment_key=info.server_key,
            api_url=settings.api_url,
            enable_local_evaluation=True,
            environment_refresh_interval_seconds=settings.refresh_seconds,
            enable_analytics=settings.enable_analytics,
            enable_events=True,
            event_processor_config=EventProcessorConfig(
                events_api_url=settings.events_api_url,
                flush_interval_seconds=settings.events_flush_seconds,
            ),
        )

    @property
    def info(self) -> EnvironmentInfo:
        return self._info

    def ready(self) -> bool:
        # The SDK logs, rather than raises, when the first document download fails.
        # Without a document it would fall back to a remote API call per evaluation
        # (which also stores every identity in Flagsmith), so OpenSmith refuses to
        # evaluate until the document is there. ``_local_evaluation`` is the SDK's
        # in-memory document (flagsmith 6.x).
        # The access settings must have come from a real document too: if they could not be
        # read, OpenSmith stays unavailable rather than serving with no restrictions.
        if getattr(self._client, "_local_evaluation", None) is None or not self.access().loaded:
            return False
        # A revoked server key, or (if a limit is set) a document too old to trust, makes the
        # environment unavailable instead of serving stale flags forever.
        if getattr(self._client, "key_rejected", False):
            return False
        loaded_at = getattr(self._client, "document_at", None)
        return not (
            self._max_staleness and loaded_at is not None and time.monotonic() - loaded_at > self._max_staleness
        )

    def access(self) -> ClientAccess:
        access = getattr(self._client, "client_access", None)
        return access if isinstance(access, ClientAccess) else ClientAccess()

    def _flags(self, subject: SubjectContext) -> Flags:
        if subject.identifier:
            return self._client.get_identity_flags(subject.identifier, traits=dict(subject.traits))
        return self._client.get_environment_flags()

    def get_flag(self, subject: SubjectContext, name: str) -> FlagView | None:
        try:
            flag = self._flags(subject).get_flag(name)
        except FlagsmithFeatureDoesNotExistError:
            return None
        if not isinstance(flag, Flag):
            return None
        return flag_view(flag)

    def all_flags(self, subject: SubjectContext) -> list[FlagView]:
        # Not counted in Flagsmith's flag analytics, on purpose: browser and mobile providers
        # poll the bulk endpoint every few seconds, so counting it would report polls, not use.
        # Single-flag evaluations (server apps) are counted.
        return [flag_view(flag) for flag in self._flags(subject).all_flags()]

    def track_exposure(self, subject: SubjectContext, flag: FlagView) -> None:
        self._client.track_exposure_event(
            feature_name=flag.name,
            identifier=subject.identifier,
            value=flag.variant,
            traits=dict(subject.traits) or None,
            metadata={"experiment_id": flag.experiment_id, "source": "opensmith"},
        )

    def track_event(
        self,
        event: str,
        identifier: str,
        value: str | int | float | bool | None,
        traits: dict[str, TraitValue],
        metadata: dict[str, Any] | None,
    ) -> None:
        self._client.track_event(
            event=event,
            identifier=identifier,
            value=value,
            traits=dict(traits) or None,
            metadata=metadata,
        )

    def close(self) -> None:
        self._client.close()


class Registry:
    """All environments OpenSmith serves, looked up by the key a caller presents."""

    def __init__(self, sources: list[FlagSource]):
        self._sources = list(sources)

    @classmethod
    def from_settings(cls, settings: Settings) -> Registry:
        sources: list[FlagSource] = []
        try:
            for server_key in settings.server_keys:
                info = fetch_environment_info(settings, server_key)
                logger.info("Serving Flagsmith environment %r (client key %s)", info.name, info.client_key)
                sources.append(FlagsmithSource(settings, info))
        except BaseException:
            cls(sources).close()  # stop the clients already started
            raise
        return cls(sources)

    def find(self, presented_key: str) -> FlagSource | None:
        for source in self._sources:
            if source.info.accepts(presented_key):
                return source
        return None

    @property
    def sources(self) -> list[FlagSource]:
        return list(self._sources)

    def close(self) -> None:
        for source in self._sources:
            try:
                source.close()
            except Exception:  # pragma: no cover - best effort at shutdown
                logger.exception("Error while closing environment %s", source.info.name)
