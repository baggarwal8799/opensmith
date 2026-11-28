"""Shared test helpers: a fake Flagsmith environment and an app built on it."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from opensmith.app import create_app
from opensmith.mapping import ClientAccess, FlagView, SubjectContext, TraitValue
from opensmith.sources import EnvironmentInfo, Registry

FIXTURES = Path(__file__).parent / "fixtures"
SPEC = Path(__file__).parent / "spec" / "ofrep-openapi.yaml"
CLIENT_KEY = "test_client_key"
SERVER_KEY = "ser.test_server_key"


@dataclass
class FakeSource:
    """A ``FlagSource`` that serves fixed flags and records what it was asked to track."""

    flags: dict[str, FlagView]
    info: EnvironmentInfo = field(
        default_factory=lambda: EnvironmentInfo(name="Test", client_key=CLIENT_KEY, server_key=SERVER_KEY)
    )
    exposures: list[tuple[SubjectContext, FlagView]] = field(default_factory=list)
    events: list[dict[str, Any]] = field(default_factory=list)
    subjects: list[SubjectContext] = field(default_factory=list)
    closed: bool = False
    is_ready: bool = True
    client_access: ClientAccess = field(default_factory=ClientAccess)

    def ready(self) -> bool:
        return self.is_ready

    def access(self) -> ClientAccess:
        return self.client_access

    def get_flag(self, subject: SubjectContext, name: str) -> FlagView | None:
        self.subjects.append(subject)
        return self.flags.get(name)

    def all_flags(self, subject: SubjectContext) -> list[FlagView]:
        self.subjects.append(subject)
        return list(self.flags.values())

    def track_exposure(self, subject: SubjectContext, flag: FlagView) -> None:
        self.exposures.append((subject, flag))

    def track_event(
        self,
        event: str,
        identifier: str,
        value: str | int | float | bool | None,
        traits: dict[str, TraitValue],
        metadata: dict[str, Any] | None,
    ) -> None:
        self.events.append(
            {"event": event, "identifier": identifier, "value": value, "traits": traits, "metadata": metadata}
        )

    def close(self) -> None:
        self.closed = True


def demo_flags() -> dict[str, FlagView]:
    """Flags shaped like the seeded demo environment."""
    flags = [
        FlagView(name="free_shipping_banner", enabled=True, value=None, feature_id=1, reason="STATIC"),
        FlagView(name="legacy_search", enabled=False, value=None, feature_id=2, reason="STATIC"),
        FlagView(
            name="discount_percent", enabled=True, value=20, feature_id=3, reason="TARGETING_MATCH; segment=india"
        ),
        FlagView(
            name="ui_config", enabled=True, value='{"accent": "#2563eb", "maxItems": 12}', feature_id=4, reason="STATIC"
        ),
        FlagView(name="maintenance_notice", enabled=False, value="Down for maintenance", feature_id=5, reason="STATIC"),
        FlagView(
            name="checkout_cta",
            enabled=True,
            value="green",
            feature_id=6,
            variant="green",
            reason="SPLIT; weight=50.0",
            experiment_id=7,
            experiment_name="Green checkout button",
            in_experiment=True,
        ),
        # Flagsmith stores decimals as strings; OpenSmith returns them as numbers.
        FlagView(name="price_ratio", enabled=True, value="0.85", feature_id=8, reason="STATIC"),
    ]
    return {flag.name: flag for flag in flags}


@pytest.fixture
def source() -> FakeSource:
    return FakeSource(flags=demo_flags())


@pytest.fixture
def client(source: FakeSource) -> TestClient:
    return TestClient(create_app(Registry([source])))


@pytest.fixture
def auth() -> dict[str, str]:
    return {"Authorization": f"Bearer {CLIENT_KEY}"}
