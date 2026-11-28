"""The HTTP API: OFREP's two evaluation endpoints plus a small tracking extension.

=========================================  =========================================
Endpoint                                   What it does
=========================================  =========================================
``POST /ofrep/v1/evaluate/flags/{key}``    OFREP: evaluate one flag (server apps).
``POST /ofrep/v1/evaluate/flags``          OFREP: evaluate every flag, with ETag and
                                           ``304 Not Modified`` (browser and mobile).
``POST /opensmith/v1/track``               Extension: record a conversion event for
                                           a Flagsmith experiment metric.
``GET  /health``                           Liveness and the environments served.
=========================================  =========================================

Callers authenticate with their Flagsmith **client-side environment key**, sent
as ``Authorization: Bearer <key>`` or ``X-API-Key: <key>``, the two schemes
OFREP defines. The key also selects the environment.
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
from collections import OrderedDict
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from starlette.concurrency import run_in_threadpool

from opensmith import __version__
from opensmith.mapping import (
    MAX_TRAIT_VALUE,
    FlagView,
    InvalidContextError,
    SubjectContext,
    check_identifier,
    check_traits,
    flag_not_found,
    for_caller,
    is_exposure,
    is_trait_value,
    is_visible,
    loads_strict,
    parse_context,
    to_ofrep_result,
)
from opensmith.sources import FlagSource, Registry

logger = logging.getLogger(__name__)

NOT_READY = "The Flagsmith environment document is not loaded yet; try again in a few seconds."

# OFREP requests are a small evaluation context; anything bigger is refused before it is read in full.
MAX_BODY_BYTES = 64 * 1024


class BodyTooLargeError(Exception):
    """The request body is over ``MAX_BODY_BYTES``."""


def _error(status: int, code: str, details: str, key: str | None = None) -> JSONResponse:
    body: dict[str, Any] = {"errorCode": code, "errorDetails": details}
    if key is not None:
        body = {"key": key, **body}
    return JSONResponse(body, status_code=status)


def _presented_key(request: Request) -> str | None:
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        token = auth[7:].strip()
        if token:
            return token
    api_key = request.headers.get("x-api-key", "").strip()
    return api_key or None


@dataclass(frozen=True)
class Caller:
    """The environment a request is for, and whether it came with the server-side key."""

    source: FlagSource
    server_key: bool


def _source_for(request: Request, registry: Registry) -> Caller | JSONResponse:
    presented = _presented_key(request)
    if presented is None:
        return JSONResponse(
            {"errorDetails": "Send your Flagsmith environment key as 'Authorization: Bearer <key>' or 'X-API-Key'."},
            status_code=401,
        )
    source = registry.find(presented)
    if source is None:
        return JSONResponse(
            {"errorDetails": "This key does not match any Flagsmith environment that OpenSmith serves."},
            status_code=403,
        )
    server_key = source.info.is_server_key(presented)
    origin = request.headers.get("origin")
    if server_key and origin and urlsplit(origin).netloc != request.headers.get("host"):
        # A request from another site's web page: the server-side key must never be used there.
        # (OpenSmith's own /docs page is same-origin and stays usable with either key.)
        return JSONResponse(
            {"errorDetails": "The server-side key is not accepted from browsers; use the client-side key."},
            status_code=403,
        )
    if not source.ready():
        return JSONResponse({"errorDetails": NOT_READY}, status_code=503, headers={"Retry-After": "5"})
    return Caller(source=source, server_key=server_key)


async def _json_body(request: Request) -> Any:
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > MAX_BODY_BYTES:
        raise BodyTooLargeError
    chunks: list[bytes] = []
    size = 0
    async for chunk in request.stream():  # also counts chunked bodies, which have no Content-Length
        size += len(chunk)
        if size > MAX_BODY_BYTES:
            raise BodyTooLargeError
        chunks.append(chunk)
    raw = b"".join(chunks)
    try:
        return loads_strict(raw or b"null")
    except ValueError as exc:
        raise ValueError(f"The request body is not valid JSON: {exc}") from exc


MAX_EVENT_NAME = 200
MAX_METADATA_KEYS = 50


def _flat_metadata(metadata: dict[str, Any]) -> bool:
    """Event metadata Flagsmith will accept: a few flat, short primitive values."""
    if len(metadata) > MAX_METADATA_KEYS:
        return False
    return all(
        is_trait_value(v) and len(str(k)) <= 200 and (not isinstance(v, str) or len(v) <= MAX_TRAIT_VALUE)
        for k, v in metadata.items()
    )


def _detail(caller: Caller, access: Any) -> bool:
    """Full metadata (reason, segment and experiment names) only for the server-side key,
    and never when the environment hides sensitive data."""
    return caller.server_key and not access.hide_sensitive_data


def _etag_for(body: dict[str, Any]) -> str:
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), default=str)
    return '"' + hashlib.sha256(canonical.encode()).hexdigest()[:32] + '"'


def _etag_matches(header: str | None, etag: str) -> bool:
    if not header:
        return False
    candidates = [part.strip() for part in header.split(",")]
    bare = etag.strip('"')
    return any(c in (etag, bare, "W/" + etag, "*") for c in candidates)


class ExposureLog:
    """Remembers recent exposures, so the same one is not sent to Flagsmith again and again.

    Browser and mobile providers poll the bulk endpoint every few seconds, and server apps
    evaluate a flag on every request. Flagsmith counts each identity once per experiment,
    so repeats add nothing but load. An exposure (environment, identity, flag, variant,
    experiment) is sent once per ``window_seconds``; a window of 0 sends every one. The
    experiment is part of the key, so a visitor is counted again in a new experiment on the
    same flag even within the window.
    """

    def __init__(
        self,
        window_seconds: float,
        max_entries: int = 100_000,
        clock: Callable[[], float] = time.monotonic,
    ):
        self._window = window_seconds
        self._max = max_entries
        self._clock = clock
        self._seen: OrderedDict[tuple[str, str, str, str, str], float] = OrderedDict()

    def is_new(self, environment: str, subject: SubjectContext, flag: FlagView) -> bool:
        """Whether to send this exposure now; it then counts as sent until ``forget`` is called."""
        if self._window <= 0:
            return True
        now = self._clock()
        key = self._key(environment, subject, flag)
        last = self._seen.get(key)
        if last is not None and now - last < self._window:
            return False
        self._seen[key] = now
        self._seen.move_to_end(key)
        while len(self._seen) > self._max:
            self._seen.popitem(last=False)
        return True

    def forget(self, environment: str, subject: SubjectContext, flag: FlagView) -> None:
        """Sending failed: let the next request try again."""
        self._seen.pop(self._key(environment, subject, flag), None)

    @staticmethod
    def _key(environment: str, subject: SubjectContext, flag: FlagView) -> tuple[str, str, str, str, str]:
        experiment = "" if flag.experiment_id is None else str(flag.experiment_id)
        return (environment, subject.identifier or "", flag.name, flag.variant or "", experiment)


def _record_exposure(source: FlagSource, subject: SubjectContext, flag: Any) -> bool:
    try:
        source.track_exposure(subject, flag)
    except Exception:  # never fail an evaluation because tracking failed
        logger.exception("Could not record exposure for %s", flag.name)
        return False
    return True


def create_app(
    registry: Registry,
    *,
    expose_on_bulk: bool = True,
    allow_origins: list[str] | None = None,
    exposure_log: ExposureLog | None = None,
) -> FastAPI:
    """Build the FastAPI app around a ``Registry`` of Flagsmith environments."""
    exposures_seen = exposure_log or ExposureLog(window_seconds=300)

    async def expose(source: FlagSource, subject: SubjectContext, flags: list[FlagView]) -> None:
        # Keyed by the environment's client-side key: names like "Production" repeat across projects.
        environment = source.info.client_key
        for flag in flags:
            if not (is_exposure(flag, subject) and exposures_seen.is_new(environment, subject, flag)):
                continue
            if not await run_in_threadpool(_record_exposure, source, subject, flag):
                exposures_seen.forget(environment, subject, flag)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        registry.close()

    app = FastAPI(
        title="OpenSmith",
        version=__version__,
        summary="OpenFeature Remote Evaluation Protocol (OFREP) for self-hosted Flagsmith",
        lifespan=lifespan,
    )

    @app.middleware("http")
    async def unexpected_errors_as_json(request: Request, call_next: Any) -> Response:
        # OFREP's generalErrorResponse, so providers get JSON they can parse, never a text page.
        # Registered before CORSMiddleware, so it runs inside it and the 500 still carries CORS
        # headers; a browser can then read it.
        try:
            response: Response = await call_next(request)
        except Exception:
            logger.exception("Unexpected error")
            return JSONResponse({"errorDetails": "OpenSmith could not evaluate the request"}, status_code=500)
        return response

    @app.exception_handler(BodyTooLargeError)
    async def body_too_large(_: Request, __: Exception) -> JSONResponse:
        return JSONResponse({"errorDetails": f"The request body is over {MAX_BODY_BYTES} bytes."}, status_code=413)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=allow_origins or ["*"],
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Authorization", "X-API-Key", "Content-Type", "If-None-Match"],
        expose_headers=["ETag"],
    )

    @app.get("/health")
    def health() -> JSONResponse:
        waiting = [source.info.name for source in registry.sources if not source.ready()]
        body = {
            "status": "loading" if waiting else "ok",
            "version": __version__,
            "environments": [source.info.name for source in registry.sources],
        }
        if waiting:
            body["waitingFor"] = waiting
        return JSONResponse(body, status_code=503 if waiting else 200)

    @app.post("/ofrep/v1/evaluate/flags/{key}")
    async def evaluate_flag(key: str, request: Request) -> Response:
        caller = _source_for(request, registry)
        if isinstance(caller, JSONResponse):
            return caller
        source, access = caller.source, caller.source.access()
        try:
            subject = for_caller(parse_context(await _json_body(request)), access, server_key=caller.server_key)
        except InvalidContextError as exc:
            return _error(400, "INVALID_CONTEXT", str(exc), key)
        except ValueError as exc:
            return _error(400, "PARSE_ERROR", str(exc), key)

        # The Flagsmith SDK is synchronous, so it runs in a worker thread, off the event loop.
        flag = await run_in_threadpool(source.get_flag, subject, key)
        if flag is None or not is_visible(flag, access, server_key=caller.server_key):
            return JSONResponse(flag_not_found(key), status_code=404)
        await expose(source, subject, [flag])
        result = to_ofrep_result(flag, detail=_detail(caller, access))
        return JSONResponse(result, status_code=400 if "errorCode" in result else 200)

    @app.post("/ofrep/v1/evaluate/flags")
    async def evaluate_flags(request: Request) -> Response:
        caller = _source_for(request, registry)
        if isinstance(caller, JSONResponse):
            return caller
        source, access = caller.source, caller.source.access()
        try:
            subject = for_caller(parse_context(await _json_body(request)), access, server_key=caller.server_key)
        except InvalidContextError as exc:
            return _error(400, "INVALID_CONTEXT", str(exc))
        except ValueError as exc:
            return _error(400, "PARSE_ERROR", str(exc))

        flags = [
            flag
            for flag in await run_in_threadpool(source.all_flags, subject)
            if is_visible(flag, access, server_key=caller.server_key)
        ]
        detail = _detail(caller, access)
        body: dict[str, Any] = {
            "flags": [to_ofrep_result(flag, detail) for flag in sorted(flags, key=lambda f: f.name)],
            "metadata": {"environment": source.info.name, "source": "opensmith"},
        }
        if expose_on_bulk:
            # Before the ETag check: the ETag does not include the identity, so a 304 can come
            # for a different visitor (a new login on the same browser). The ExposureLog stops
            # the same visitor's polls from sending the exposure again.
            await expose(source, subject, flags)
        etag = _etag_for(body)
        if _etag_matches(request.headers.get("if-none-match"), etag):
            return Response(status_code=304, headers={"ETag": etag})
        return JSONResponse(body, headers={"ETag": etag})

    @app.post("/opensmith/v1/track")
    async def track(request: Request) -> Response:
        caller = _source_for(request, registry)
        if isinstance(caller, JSONResponse):
            return caller
        source, access = caller.source, caller.source.access()
        try:
            body = await _json_body(request)
        except ValueError as exc:
            return _error(400, "PARSE_ERROR", str(exc))
        if not isinstance(body, dict):
            return _error(400, "INVALID_CONTEXT", "The request body must be a JSON object.")

        event = body.get("event")
        targeting_key = body.get("targetingKey")
        value = body.get("value")
        traits = body.get("traits")
        if traits is None:
            traits = {}
        metadata = body.get("metadata")
        if not isinstance(event, str) or not event.strip():
            return _error(400, "INVALID_CONTEXT", "'event' must be a non-empty string.")
        event = event.strip()
        if len(event) > MAX_EVENT_NAME:
            return _error(400, "INVALID_CONTEXT", f"'event' must be at most {MAX_EVENT_NAME} characters.")
        if event.startswith("$"):
            return _error(400, "INVALID_CONTEXT", "Event names starting with '$' are reserved by Flagsmith.")
        if not isinstance(targeting_key, str) or not targeting_key:
            return _error(
                400,
                "TARGETING_KEY_MISSING",
                "'targetingKey' is required, so Flagsmith can join the event to the identity's exposure.",
            )
        if value is not None and not is_trait_value(value):
            return _error(400, "INVALID_CONTEXT", "'value' must be a string, number or boolean.")
        if not isinstance(traits, dict) or (metadata is not None and not isinstance(metadata, dict)):
            return _error(400, "INVALID_CONTEXT", "'traits' and 'metadata' must be JSON objects.")
        if metadata is not None and not _flat_metadata(metadata):
            return _error(
                400,
                "INVALID_CONTEXT",
                f"'metadata' must have at most {MAX_METADATA_KEYS} keys, each a string, number or boolean"
                f" of at most {MAX_TRAIT_VALUE} characters.",
            )

        clean_traits = {k: v for k, v in traits.items() if is_trait_value(v)}
        if not caller.server_key and not access.allow_client_traits:
            clean_traits = {}
        try:
            check_identifier(targeting_key)
            check_traits(clean_traits)
        except InvalidContextError as exc:
            return _error(400, "INVALID_CONTEXT", str(exc))
        try:
            await run_in_threadpool(source.track_event, event, targeting_key, value, clean_traits, metadata)
        except ValueError as exc:  # the SDK refuses some names and values
            return _error(400, "INVALID_CONTEXT", str(exc))
        return JSONResponse({"accepted": True}, status_code=202)

    app.openapi = lambda: _openapi(app)  # type: ignore[method-assign]
    return app


EVALUATION_BODY = {
    "type": "object",
    "required": ["context"],
    "properties": {
        "context": {
            "type": "object",
            "description": "targetingKey becomes the Flagsmith identity; other primitive values become traits.",
            "properties": {"targetingKey": {"type": "string"}},
            "additionalProperties": True,
        }
    },
    "example": {"context": {"targetingKey": "alice", "country": "IN"}},
}
TRACK_BODY = {
    "type": "object",
    "required": ["event", "targetingKey"],
    "properties": {
        "event": {"type": "string", "maxLength": MAX_EVENT_NAME},
        "targetingKey": {"type": "string"},
        "value": {"type": ["string", "number", "boolean"]},
        "traits": {"type": "object"},
        "metadata": {"type": "object"},
    },
    "example": {"event": "purchase", "targetingKey": "alice", "value": 49},
}


def _openapi(app: FastAPI) -> dict[str, Any]:
    """The API description behind /docs, with the request bodies and the two key schemes,
    so "Authorize" and "Try it out" work (the handlers read the raw request themselves)."""
    if app.openapi_schema:
        return app.openapi_schema
    from fastapi.openapi.utils import get_openapi

    schema = get_openapi(title=app.title, version=app.version, summary=app.summary, routes=app.routes)
    schema.setdefault("components", {})["securitySchemes"] = {
        "BearerAuth": {"type": "http", "scheme": "bearer", "description": "Your Flagsmith client-side environment key"},
        "ApiKeyAuth": {"type": "apiKey", "in": "header", "name": "X-API-Key"},
    }
    keyed: list[dict[str, list[str]]] = [{"BearerAuth": []}, {"ApiKeyAuth": []}]
    for path, body in (
        ("/ofrep/v1/evaluate/flags/{key}", EVALUATION_BODY),
        ("/ofrep/v1/evaluate/flags", EVALUATION_BODY),
        ("/opensmith/v1/track", TRACK_BODY),
    ):
        operation = schema["paths"][path]["post"]
        operation["security"] = keyed
        operation["requestBody"] = {"required": True, "content": {"application/json": {"schema": body}}}
    app.openapi_schema = schema
    return schema
