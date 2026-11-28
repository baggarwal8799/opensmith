"""Translate between OpenFeature/OFREP shapes and Flagsmith shapes.

Everything in this module is a pure function: no network, no state. That keeps
the rules that decide what a client receives in one place, and easy to test.

The rules (also in the README):

* A flag with **no value** is an on/off flag. OFREP gets ``value = enabled``
  (a boolean). A disabled flag gets reason ``DISABLED``.
* A flag **with a value** is a remote-config or multivariate flag. OFREP gets
  the value, typed: bool, int, float, string, or an object when the string
  holds a JSON object.
* A **disabled** flag with a value gets no ``value`` at all. In OFREP terms that
  is a *code default*, so the app keeps the default written in its code.
* A flag the engine could not evaluate (reason ``ERROR; …``, for example a
  circular dependency between flags) is an evaluation failure, not a value.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

# Reasons OFREP allows in a success response (openapi.yaml, evaluationSuccess).
OFREP_REASONS = frozenset({"STATIC", "TARGETING_MATCH", "SPLIT", "DISABLED", "UNKNOWN"})

TraitValue = str | int | float | bool


class InvalidContextError(ValueError):
    """The evaluation context cannot be used. Maps to OFREP ``INVALID_CONTEXT``."""


def _reject_constant(name: str) -> None:
    raise ValueError(f"{name} is not valid JSON")


def _finite_float(text: str) -> float:
    value = float(text)
    if not math.isfinite(value):  # 1e400 parses to inf
        raise ValueError(f"{text} is out of range for a JSON number")
    return value


def loads_strict(text: str | bytes) -> Any:
    """``json.loads`` that rejects ``NaN``, ``Infinity``, ``-Infinity`` and out-of-range numbers like ``1e400``.

    Python accepts those tokens by default, but they are not JSON: passed on as
    traits or event values they would make Flagsmith reject a whole event batch,
    and in a response they cannot be rendered at all.
    """
    try:
        return json.loads(text, parse_constant=_reject_constant, parse_float=_finite_float)
    except RecursionError as exc:  # absurdly deep nesting
        raise ValueError("the JSON is nested too deeply") from exc


def is_trait_value(value: Any) -> bool:
    """A value Flagsmith can store as a trait: string, boolean, int, or finite float."""
    if isinstance(value, float):
        return math.isfinite(value)
    return isinstance(value, (str, bool, int))


@dataclass(frozen=True)
class SubjectContext:
    """Who a flag is evaluated for: the OpenFeature context, split for Flagsmith."""

    identifier: str | None
    traits: dict[str, TraitValue]


@dataclass(frozen=True)
class FlagView:
    """The parts of a Flagsmith flag that OpenSmith needs.

    The Flagsmith SDK's ``Flag`` objects are converted to this so the mapping
    rules do not depend on SDK internals, and tests can build flags by hand.
    """

    name: str
    enabled: bool
    value: Any
    feature_id: int | None = None
    variant: str | None = None
    reason: str | None = None
    experiment_id: int | None = None
    experiment_name: str | None = None
    in_experiment: bool = False


@dataclass(frozen=True)
class ClientAccess:
    """What Flagsmith lets a caller see, read from the environment document.

    Flagsmith applies these settings when an app calls it with the public
    client-side key. OpenSmith holds a server-side key, so it must apply them
    itself to callers that present the client-side key:

    * ``server_only_feature_ids``: flags marked "server-side only" in the project;
    * ``allow_client_traits``: the environment's "Persist traits when using client-side SDK
      keys" switch; when it is off, Flagsmith ignores traits sent with the client-side key;
    * ``hide_disabled_flags``: "Hide disabled flags from SDKs" (the environment's
      setting, or the project's when the environment does not set it);
    * ``stop_serving``: the organisation is not allowed to serve flags;
    * ``hide_sensitive_data``: the environment's "Hide sensitive data" switch.
    """

    server_only_feature_ids: frozenset[int] = frozenset()
    allow_client_traits: bool = True
    hide_disabled_flags: bool = False
    stop_serving: bool = False
    hide_sensitive_data: bool = False
    loaded: bool = False  # read from a real environment document; until then OpenSmith answers 503

    @classmethod
    def from_document(cls, document: Mapping[str, Any]) -> ClientAccess:
        project = document.get("project") or {}
        organisation = project.get("organisation") or {}
        hide = document.get("hide_disabled_flags")
        if hide is None:
            hide = project.get("hide_disabled_flags")
        allow = document.get("allow_client_traits")
        return cls(
            server_only_feature_ids=frozenset(
                int(feature_id) for feature_id in project.get("server_key_only_feature_ids") or []
            ),
            allow_client_traits=True if allow is None else bool(allow),
            hide_disabled_flags=bool(hide),
            stop_serving=bool(organisation.get("stop_serving_flags")),
            hide_sensitive_data=bool(document.get("hide_sensitive_data")),
            loaded=True,
        )


def is_visible(flag: FlagView, access: ClientAccess, *, server_key: bool) -> bool:
    """Whether a caller may see ``flag``, as Flagsmith's own API would decide.

    Disabled flags are hidden from every SDK key when the environment says so;
    server-side-only flags are hidden from callers using the client-side key.
    """
    if access.stop_serving:
        return False
    if access.hide_disabled_flags and not flag.enabled:
        return False
    return server_key or flag.feature_id not in access.server_only_feature_ids


def for_caller(subject: SubjectContext, access: ClientAccess, *, server_key: bool) -> SubjectContext:
    """Drop the caller's traits when the environment ignores client-side traits."""
    if server_key or access.allow_client_traits or not subject.traits:
        return subject
    return SubjectContext(identifier=subject.identifier, traits={})


def parse_context(body: Any) -> SubjectContext:
    """Read an OFREP request body into an identifier and Flagsmith traits.

    ``targetingKey`` becomes the Flagsmith identity identifier. Every other
    property with a primitive value becomes a trait. Nested objects and lists
    are skipped, because Flagsmith traits can only hold primitive values.
    """
    if not isinstance(body, Mapping):
        raise InvalidContextError("The request body must be a JSON object.")
    context = body.get("context")
    if context is None:
        raise InvalidContextError("The request body must have a 'context' object.")
    if not isinstance(context, Mapping):
        raise InvalidContextError("'context' must be a JSON object.")

    targeting_key = context.get("targetingKey")
    if targeting_key is not None and not isinstance(targeting_key, str):
        raise InvalidContextError("'targetingKey' must be a string.")
    check_identifier(targeting_key)
    identifier = targeting_key or None

    traits: dict[str, TraitValue] = {}
    for key, value in context.items():
        if key == "targetingKey":
            continue
        if is_trait_value(value):
            traits[str(key)] = value
    check_traits(traits)
    return SubjectContext(identifier=identifier, traits=traits)


# Limits that match what Flagsmith accepts, so one oversized request cannot make Flagsmith
# refuse a whole batch of events (other users' exposures and purchases included).
MAX_IDENTIFIER = 2000
MAX_TRAITS = 100
MAX_TRAIT_KEY = 200
MAX_TRAIT_VALUE = 2000


def check_identifier(identifier: str | None) -> None:
    if identifier is not None and len(identifier) > MAX_IDENTIFIER:
        raise InvalidContextError(f"'targetingKey' is over {MAX_IDENTIFIER} characters.")


def check_traits(traits: Mapping[str, Any]) -> None:
    if len(traits) > MAX_TRAITS:
        raise InvalidContextError(f"The context has over {MAX_TRAITS} attributes.")
    for key, value in traits.items():
        if len(key) > MAX_TRAIT_KEY:
            raise InvalidContextError(f"Attribute names must be at most {MAX_TRAIT_KEY} characters.")
        if isinstance(value, str) and len(value) > MAX_TRAIT_VALUE:
            raise InvalidContextError(f"Attribute '{key[:40]}' is over {MAX_TRAIT_VALUE} characters.")


def is_evaluation_error(flag: FlagView) -> bool:
    """The engine could not evaluate this flag reliably (reason ``ERROR; code=…``)."""
    return (flag.reason or "").strip().upper().startswith("ERROR")


def map_reason(flag: FlagView) -> str:
    """Map a Flagsmith evaluation reason to an OFREP reason.

    The Flagsmith engine reports ``STATIC``, ``DEFAULT``, ``TARGETING_MATCH;
    segment=<name>``, ``SPLIT; weight=<n>`` and a few others. OFREP has no
    ``DEFAULT``, so a default value that no rule matched is reported as
    ``STATIC``. The full Flagsmith reason is kept in the metadata.
    """
    if not flag.enabled:
        return "DISABLED"
    reason = (flag.reason or "").strip()
    if not reason:
        return "STATIC"
    head = reason.split(";", 1)[0].strip().upper()
    if head in ("STATIC", "DEFAULT"):
        return "STATIC"
    if head == "TARGETING_MATCH" or head.startswith("IDENTITY"):
        return "TARGETING_MATCH"
    if head == "SPLIT":
        return "SPLIT"
    return "UNKNOWN"


def has_value(value: Any) -> bool:
    """Whether a Flagsmith flag carries a value (remote config), not just on/off."""
    return value is not None and value != ""


_DECIMAL = re.compile(r"-?(?:0|[1-9][0-9]*)\.[0-9]+")


def typed_value(value: Any) -> Any:
    """Return a Flagsmith flag value as the most specific OFREP type.

    Flagsmith stores remote-config values as strings, ints or booleans:

    * It already turns a whole number typed in the dashboard into an int, but it
      keeps a decimal such as ``0.85`` as the string ``"0.85"``. OpenSmith returns
      a plain decimal string as a float, so ``getNumberValue`` works, but only
      when it round-trips exactly. ``"1.10"`` (which would lose its trailing zero)
      stays a string.
    * A string that holds a JSON object is returned as an object, so
      ``getObjectValue`` works. JSON arrays and other strings stay strings,
      because OFREP object flags must be objects.
    """
    if isinstance(value, str):
        stripped = value.strip()
        if _DECIMAL.fullmatch(stripped):
            number = float(stripped)
            if math.isfinite(number) and repr(number) == stripped:
                return number
            return value
        if stripped.startswith("{"):
            try:
                parsed = loads_strict(stripped)
            except ValueError:
                return value
            if isinstance(parsed, dict):
                return parsed
    return value


def flag_metadata(flag: FlagView, detail: bool = True) -> dict[str, str | int | float | bool]:
    """Flat metadata for an OFREP response: string, number and boolean values only.

    With ``detail`` off (callers using the public client-side key, or an environment that
    hides sensitive data) it leaves out what would reveal targeting: Flagsmith's reason,
    segment names and experiment names. The experiment id and enrolment stay, because
    apps need them to know they are in an experiment.
    """
    metadata: dict[str, str | int | float | bool] = {"source": "flagsmith"}
    if flag.feature_id is not None:
        metadata["flagsmithFeatureId"] = flag.feature_id
    if flag.experiment_id is not None:
        metadata["experimentId"] = flag.experiment_id
        metadata["inExperiment"] = flag.in_experiment
    if not detail:
        return metadata
    if flag.reason:
        metadata["flagsmithReason"] = flag.reason
        if "segment=" in flag.reason:
            metadata["segment"] = flag.reason.split("segment=", 1)[1].strip()
    if flag.experiment_name:
        metadata["experimentName"] = flag.experiment_name
    return metadata


def to_ofrep_success(flag: FlagView, detail: bool = True) -> dict[str, Any]:
    """Build one OFREP ``evaluationSuccess`` object for a Flagsmith flag."""
    result: dict[str, Any] = {"key": flag.name, "reason": map_reason(flag)}

    # "variant" is optional in the OFREP spec, but some official providers
    # (openfeature-provider-ofrep for Python 0.3) fail without it, so it is
    # always sent.
    if not has_value(flag.value):
        result["value"] = bool(flag.enabled)
        result["variant"] = "enabled" if flag.enabled else "disabled"
    elif flag.enabled:
        result["value"] = typed_value(flag.value)
        result["variant"] = flag.variant or "default"
    else:
        # A disabled flag with a value gets no "value": the client uses its code default.
        result["variant"] = "disabled"

    result["metadata"] = flag_metadata(flag, detail)
    return result


def to_ofrep_failure(flag: FlagView) -> dict[str, Any]:
    """An OFREP ``evaluationFailure`` for a flag the engine could not evaluate."""
    return {
        "key": flag.name,
        "errorCode": "GENERAL",
        "errorDetails": f"Flagsmith could not evaluate this flag ({flag.reason})",
    }


def to_ofrep_result(flag: FlagView, detail: bool = True) -> dict[str, Any]:
    """Success, or failure when the engine reported an evaluation error."""
    return to_ofrep_failure(flag) if is_evaluation_error(flag) else to_ofrep_success(flag, detail)


def flag_not_found(key: str) -> dict[str, str]:
    """The OFREP ``flagNotFound`` body."""
    return {
        "key": key,
        "errorCode": "FLAG_NOT_FOUND",
        "errorDetails": f"Flag '{key}' was not found in this Flagsmith environment",
    }


def is_exposure(flag: FlagView, subject: SubjectContext) -> bool:
    """Whether serving ``flag`` to ``subject`` counts as an experiment exposure.

    This matches the rule in Flagsmith's own SDKs (``get_experiment_flag``): the
    flag is enabled, it belongs to a running experiment that this identity is
    enrolled in, the flag resolved to a variant, and there is an identifier to
    join the exposure with later conversion events.
    """
    return bool(
        subject.identifier
        and not is_evaluation_error(flag)
        and flag.enabled
        and flag.experiment_id is not None
        and flag.in_experiment
        and flag.variant
    )
