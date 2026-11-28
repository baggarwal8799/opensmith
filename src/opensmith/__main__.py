"""Run OpenSmith: ``python -m opensmith`` (or the ``opensmith`` command)."""

from __future__ import annotations

import logging
import sys

import httpx
import uvicorn

from opensmith.app import ExposureLog, create_app
from opensmith.config import Settings
from opensmith.sources import Registry


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        settings = Settings.from_env()
    except ValueError as exc:
        print(f"opensmith: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc

    try:
        registry = Registry.from_settings(settings)
    except (RuntimeError, httpx.HTTPError, httpx.InvalidURL) as exc:
        print(f"opensmith: cannot load the Flagsmith environments: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    app = create_app(
        registry,
        expose_on_bulk=settings.expose_on_bulk,
        allow_origins=settings.allow_origins,
        exposure_log=ExposureLog(window_seconds=settings.exposure_window_seconds),
    )
    uvicorn.run(app, host=settings.host, port=settings.port, log_level="info")


if __name__ == "__main__":
    main()
