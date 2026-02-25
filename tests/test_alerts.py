"""Tests for alerts.py decision logic."""

import pytest

from alerts import (
    build_aggregated_alert_payload,
    channel_severity_allows,
    get_alert_definition,
    is_within_quiet_hours,
    normalize_language,
    normalize_severity,
    severity_rank,
)


class TestNormalizeSeverity:
    def test_known_values(self):
        assert normalize_severity("critical") == "critical"
        assert normalize_severity("WARNING") == "warning"
        assert normalize_severity("  Info  ") == "info"

    def test_invalid_falls_to_default(self):
        assert normalize_severity("urgent") == "warning"
        assert normalize_severity(None) == "warning"
        assert normalize_severity("") == "warning"

    def test_custom_default(self):
        assert normalize_severity("bad", default="info") == "info"


class TestSeverityRank:
    def test_ordering(self):
        assert severity_rank("info") < severity_rank("warning")
        assert severity_rank("warning") < severity_rank("critical")


class TestQuietHours:
    def test_disabled_always_false(self):
        assert not is_within_quiet_hours(enabled=False, start_hour=23, end_hour=7, current_hour=1)

    def test_same_start_end_always_false(self):
        assert not is_within_quiet_hours(enabled=True, start_hour=10, end_hour=10, current_hour=10)

    def test_normal_range(self):
        # 8..17
        assert is_within_quiet_hours(enabled=True, start_hour=8, end_hour=17, current_hour=12)
        assert not is_within_quiet_hours(enabled=True, start_hour=8, end_hour=17, current_hour=18)

    def test_wrap_around_midnight(self):
        # 23..7
        assert is_within_quiet_hours(enabled=True, start_hour=23, end_hour=7, current_hour=0)
        assert is_within_quiet_hours(enabled=True, start_hour=23, end_hour=7, current_hour=23)
        assert not is_within_quiet_hours(enabled=True, start_hour=23, end_hour=7, current_hour=8)

    def test_full_day_coverage(self):
        # 0..23 — all hours except 23
        assert is_within_quiet_hours(enabled=True, start_hour=0, end_hour=23, current_hour=12)
        assert not is_within_quiet_hours(enabled=True, start_hour=0, end_hour=23, current_hour=23)


class TestChannelSeverityAllows:
    def test_critical_passes_warning_min(self):
        assert channel_severity_allows(alert_severity="critical", channel_min_severity="warning")

    def test_warning_blocked_by_critical_min(self):
        assert not channel_severity_allows(alert_severity="warning", channel_min_severity="critical")

    def test_same_severity_allowed(self):
        assert channel_severity_allows(alert_severity="warning", channel_min_severity="warning")

    def test_info_blocked_by_warning_min(self):
        assert not channel_severity_allows(alert_severity="info", channel_min_severity="warning")


class TestGetAlertDefinition:
    def test_known_reason_pt_br(self):
        defn = get_alert_definition("FALHA_EXECUCAO", "pt-BR")
        assert defn["severity"] == "critical"
        assert defn["reason"] == "FALHA_EXECUCAO"
        assert "execucao" in defn["title"].lower()

    def test_known_reason_en_us(self):
        defn = get_alert_definition("FALHA_EXECUCAO", "en-US")
        assert defn["severity"] == "critical"
        assert "failure" in defn["title"].lower()

    def test_unknown_reason_returns_default(self):
        defn = get_alert_definition("SOMETHING_NEW", "pt-BR")
        assert defn["severity"] == "warning"
        assert defn["reason"] == "SOMETHING_NEW"

    def test_case_insensitive_reason(self):
        defn = get_alert_definition("downloads_com_falha", "en-US")
        assert defn["severity"] == "warning"
        assert defn["reason"] == "DOWNLOADS_COM_FALHA"


class TestBuildAggregatedPayload:
    def test_empty_returns_none(self):
        assert build_aggregated_alert_payload([]) is None

    def test_single_event(self):
        events = [{"severity": "warning", "reason": "DOWNLOADS_COM_FALHA"}]
        payload = build_aggregated_alert_payload(events, language="pt-BR")
        assert payload is not None
        assert payload["severity"] == "warning"
        assert payload["event_count"] == 1

    def test_multiple_events_highest_severity_wins(self):
        events = [
            {"severity": "info", "reason": "X"},
            {"severity": "critical", "reason": "FALHA_EXECUCAO"},
            {"severity": "warning", "reason": "Y"},
        ]
        payload = build_aggregated_alert_payload(events, language="en-US")
        assert payload["severity"] == "critical"
        assert payload["event_count"] == 3
        assert "run-alerts" in payload["subject"]


class TestNormalizeLanguage:
    def test_known_values(self):
        assert normalize_language("pt-BR") == "pt-BR"
        assert normalize_language("en-US") == "en-US"
        assert normalize_language("pt") == "pt-BR"
        assert normalize_language("en") == "en-US"

    def test_invalid_defaults(self):
        assert normalize_language("fr") == "pt-BR"
        assert normalize_language(None) == "pt-BR"
