"""The rules that turn a Flagsmith flag into an OFREP answer."""

from __future__ import annotations

import pytest

from opensmith.mapping import (
    FlagView,
    InvalidContextError,
    SubjectContext,
    flag_metadata,
    flag_not_found,
    is_exposure,
    map_reason,
    parse_context,
    to_ofrep_success,
    typed_value,
)


class TestParseContext:
    def test_targeting_key_becomes_identifier_and_primitives_become_traits(self) -> None:
        subject = parse_context(
            {"context": {"targetingKey": "u1", "country": "IN", "age": 30, "pro": True, "score": 1.5}}
        )
        assert subject.identifier == "u1"
        assert subject.traits == {"country": "IN", "age": 30, "pro": True, "score": 1.5}

    def test_nested_values_are_skipped_because_traits_must_be_primitive(self) -> None:
        subject = parse_context({"context": {"targetingKey": "u1", "address": {"city": "Pune"}, "tags": ["a"]}})
        assert subject.traits == {}

    def test_missing_or_empty_targeting_key_means_no_identity(self) -> None:
        assert parse_context({"context": {}}).identifier is None
        assert parse_context({"context": {"targetingKey": ""}}).identifier is None

    @pytest.mark.parametrize(
        "body",
        [None, [], "text", {}, {"context": None}, {"context": "x"}, {"context": {"targetingKey": 5}}],
    )
    def test_bad_bodies_are_invalid_context(self, body: object) -> None:
        with pytest.raises(InvalidContextError):
            parse_context(body)


class TestReason:
    @pytest.mark.parametrize(
        ("flagsmith_reason", "ofrep_reason"),
        [
            ("STATIC", "STATIC"),
            ("DEFAULT", "STATIC"),
            (None, "STATIC"),
            ("", "STATIC"),
            ("TARGETING_MATCH; segment=india", "TARGETING_MATCH"),
            ("TARGETING_MATCH; segment=identity_overrides", "TARGETING_MATCH"),
            ("IDENTITY_OVERRIDE", "TARGETING_MATCH"),
            ("SPLIT; weight=50.0", "SPLIT"),
            ("CIRCULAR_DEPENDENCY", "UNKNOWN"),
        ],
    )
    def test_enabled_flags(self, flagsmith_reason: str | None, ofrep_reason: str) -> None:
        assert map_reason(FlagView(name="f", enabled=True, value=None, reason=flagsmith_reason)) == ofrep_reason

    def test_disabled_flag_is_always_disabled(self) -> None:
        assert map_reason(FlagView(name="f", enabled=False, value="x", reason="SPLIT; weight=5")) == "DISABLED"


class TestTypedValue:
    def test_json_object_string_becomes_object(self) -> None:
        assert typed_value('{"a": 1}') == {"a": 1}

    @pytest.mark.parametrize("value", ["[1, 2]", "{not json", "hello", 10, 1.5, True])
    def test_everything_else_is_unchanged(self, value: object) -> None:
        assert typed_value(value) == value


class TestToOfrepSuccess:
    def test_on_off_flag_returns_enabled_as_boolean(self) -> None:
        on = to_ofrep_success(FlagView(name="banner", enabled=True, value=None, reason="STATIC"))
        off = to_ofrep_success(FlagView(name="banner", enabled=False, value="", reason="STATIC"))
        assert (on["value"], on["reason"], on["variant"]) == (True, "STATIC", "enabled")
        assert (off["value"], off["reason"], off["variant"]) == (False, "DISABLED", "disabled")

    def test_value_flag_returns_typed_value(self) -> None:
        result = to_ofrep_success(FlagView(name="discount", enabled=True, value=20, reason="DEFAULT"))
        assert result["value"] == 20
        assert result["variant"] == "default"

    def test_disabled_value_flag_defers_to_code_default(self) -> None:
        result = to_ofrep_success(FlagView(name="notice", enabled=False, value="Down", reason="STATIC"))
        assert "value" not in result
        assert result["reason"] == "DISABLED"

    def test_multivariate_flag_reports_its_variant(self) -> None:
        flag = FlagView(name="cta", enabled=True, value="green", variant="green", reason="SPLIT; weight=50")
        result = to_ofrep_success(flag)
        assert (result["value"], result["variant"], result["reason"]) == ("green", "green", "SPLIT")

    def test_every_success_has_a_variant(self) -> None:
        # The Python OFREP provider 0.3 fails without one, although the spec makes it optional.
        for flag in (
            FlagView(name="a", enabled=True, value=None),
            FlagView(name="b", enabled=False, value=None),
            FlagView(name="c", enabled=True, value="x"),
            FlagView(name="d", enabled=False, value="x"),
        ):
            assert isinstance(to_ofrep_success(flag)["variant"], str)


class TestMetadata:
    def test_metadata_is_flat_and_carries_experiment_and_segment(self) -> None:
        flag = FlagView(
            name="cta",
            enabled=True,
            value="green",
            feature_id=9,
            variant="green",
            reason="TARGETING_MATCH; segment=beta",
            experiment_id=2,
            experiment_name="Green",
            in_experiment=True,
        )
        metadata = flag_metadata(flag)
        assert metadata == {
            "source": "flagsmith",
            "flagsmithFeatureId": 9,
            "flagsmithReason": "TARGETING_MATCH; segment=beta",
            "segment": "beta",
            "experimentId": 2,
            "inExperiment": True,
            "experimentName": "Green",
        }
        assert all(isinstance(v, (str, int, float, bool)) for v in metadata.values())

    def test_flag_not_found_body(self) -> None:
        assert flag_not_found("x")["errorCode"] == "FLAG_NOT_FOUND"


class TestIsExposure:
    experiment_flag = FlagView(
        name="cta", enabled=True, value="green", variant="green", experiment_id=1, in_experiment=True
    )
    someone = SubjectContext(identifier="u1", traits={})

    def test_enrolled_identity_with_variant_is_an_exposure(self) -> None:
        assert is_exposure(self.experiment_flag, self.someone)

    @pytest.mark.parametrize(
        "change",
        [
            {"enabled": False},
            {"experiment_id": None},
            {"in_experiment": False},
            {"variant": None},
        ],
    )
    def test_anything_less_is_not(self, change: dict[str, object]) -> None:
        flag = FlagView(**{**self.experiment_flag.__dict__, **change})  # type: ignore[arg-type]
        assert not is_exposure(flag, self.someone)

    def test_no_identifier_is_not_an_exposure(self) -> None:
        assert not is_exposure(self.experiment_flag, SubjectContext(identifier=None, traits={}))
