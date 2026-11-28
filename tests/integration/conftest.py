"""Fixtures shared by the integration tests: the demo's keys and a Flagsmith admin login."""

from __future__ import annotations

import os
import time

import pytest

from tests.integration.test_live import FLAGSMITH, OPENSMITH, call, env


@pytest.fixture(scope="module")
def keys() -> dict[str, str]:
    values = env()
    # /health is 503 while the environment document loads; give it time.
    deadline = time.time() + 60
    status, _, _ = call("GET", f"{OPENSMITH}/health")
    while status != 200 and time.time() < deadline:
        time.sleep(2)
        status, _, _ = call("GET", f"{OPENSMITH}/health")
    if status != 200:
        message = f"OpenSmith is not ready at {OPENSMITH} (status {status})"
        if os.environ.get("CI"):
            pytest.fail(message)  # in CI a missing stack is a failure, never a silent skip
        pytest.skip(message)
    return values


@pytest.fixture(scope="module")
def admin(keys: dict[str, str]) -> dict[str, str]:
    status, login, _ = call(
        "POST",
        f"{FLAGSMITH}/api/v1/auth/login/",
        {"email": keys["FLAGSMITH_ADMIN_EMAIL"], "password": keys["FLAGSMITH_ADMIN_PASSWORD"]},
    )
    assert status == 200, login
    return {"Authorization": f"Token {login['key']}"}
