"""Tests for alerts.py decision logic."""

from monitor_instagram.alerts import (
    build_aggregated_alert_payload,
    channel_severity_allows,
    get_alert_definition,
    is_within_quiet_hours,
    normalize_language,
    normalize_severity,
    severity_rank,
    send_test_notification,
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
        assert "parou com erro" in defn["title"].lower()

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


class TestSendTestNotification:
    def test_no_env_vars_skips_both(self, monkeypatch):
        monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
        monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)
        monkeypatch.delenv("SMTP_HOST", raising=False)
        monkeypatch.delenv("SMTP_FROM", raising=False)
        monkeypatch.delenv("SMTP_TO", raising=False)

        out = send_test_notification()
        assert out["telegram"].startswith("skipped")
        assert out["smtp"].startswith("skipped")

    def test_telegram_ok_and_smtp_skipped(self, monkeypatch):
        monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "t")
        monkeypatch.setenv("TELEGRAM_CHAT_ID", "c")
        monkeypatch.delenv("SMTP_HOST", raising=False)
        monkeypatch.delenv("SMTP_FROM", raising=False)
        monkeypatch.delenv("SMTP_TO", raising=False)

        class DummyResp:
            ok = True
            status_code = 200
            text = "ok"

        class DummyRequests:
            @staticmethod
            def post(*args, **kwargs):
                return DummyResp()

        monkeypatch.setitem(__import__("sys").modules, "requests", DummyRequests)

        out = send_test_notification()
        assert out["telegram"] == "ok"
        assert out["smtp"].startswith("skipped")

    def test_telegram_http_error(self, monkeypatch):
        monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "t")
        monkeypatch.setenv("TELEGRAM_CHAT_ID", "c")

        class DummyResp:
            ok = False
            status_code = 500
            text = "boom" * 100

        class DummyRequests:
            @staticmethod
            def post(*args, **kwargs):
                return DummyResp()

        monkeypatch.setitem(__import__("sys").modules, "requests", DummyRequests)

        out = send_test_notification()
        assert out["telegram"].startswith("error: HTTP 500")

    def test_telegram_exception(self, monkeypatch):
        monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "t")
        monkeypatch.setenv("TELEGRAM_CHAT_ID", "c")

        class DummyRequests:
            @staticmethod
            def post(*args, **kwargs):
                raise RuntimeError("no network")

        monkeypatch.setitem(__import__("sys").modules, "requests", DummyRequests)

        out = send_test_notification()
        assert out["telegram"].startswith("error:")

    def test_smtp_ok_with_ssl_and_login(self, monkeypatch):
        monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
        monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)

        monkeypatch.setenv("SMTP_HOST", "smtp.example.com")
        monkeypatch.setenv("SMTP_FROM", "from@example.com")
        monkeypatch.setenv("SMTP_TO", "to@example.com")
        monkeypatch.setenv("SMTP_PORT", "465")
        monkeypatch.setenv("SMTP_USER", "u")
        monkeypatch.setenv("SMTP_PASS", "p")
        monkeypatch.setenv("SMTP_USE_SSL", "true")

        calls = {"login": 0, "send": 0, "quit": 0}

        class DummyServer:
            def __init__(self, host, port, timeout):
                self.host = host
                self.port = port
                self.timeout = timeout

            def login(self, user, password):
                calls["login"] += 1

            def send_message(self, msg):
                calls["send"] += 1

            def quit(self):
                calls["quit"] += 1

        class DummySmtplib:
            @staticmethod
            def SMTP_SSL(host, port, timeout):
                return DummyServer(host, port, timeout)

        monkeypatch.setitem(__import__("sys").modules, "smtplib", DummySmtplib)

        out = send_test_notification()
        assert out["smtp"] == "ok"
        assert calls["login"] == 1
        assert calls["send"] == 1
        assert calls["quit"] == 1

    def test_smtp_ok_without_ssl_starttls(self, monkeypatch):
        monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
        monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)

        monkeypatch.setenv("SMTP_HOST", "smtp.example.com")
        monkeypatch.setenv("SMTP_FROM", "from@example.com")
        monkeypatch.setenv("SMTP_TO", "to@example.com")
        monkeypatch.setenv("SMTP_PORT", "587")
        monkeypatch.delenv("SMTP_USER", raising=False)
        monkeypatch.delenv("SMTP_PASS", raising=False)
        monkeypatch.setenv("SMTP_USE_SSL", "false")

        calls = {"starttls": 0, "send": 0, "quit": 0}

        class DummyServer:
            def __init__(self, host, port, timeout):
                self.host = host
                self.port = port
                self.timeout = timeout

            def starttls(self):
                calls["starttls"] += 1

            def send_message(self, msg):
                calls["send"] += 1

            def quit(self):
                calls["quit"] += 1

        class DummySmtplib:
            @staticmethod
            def SMTP(host, port, timeout):
                return DummyServer(host, port, timeout)

        monkeypatch.setitem(__import__("sys").modules, "smtplib", DummySmtplib)

        out = send_test_notification()
        assert out["smtp"] == "ok"
        assert calls["starttls"] == 1
        assert calls["send"] == 1
        assert calls["quit"] == 1

    def test_smtp_exception(self, monkeypatch):
        monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
        monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)

        monkeypatch.setenv("SMTP_HOST", "smtp.example.com")
        monkeypatch.setenv("SMTP_FROM", "from@example.com")
        monkeypatch.setenv("SMTP_TO", "to@example.com")

        class DummySmtplib:
            @staticmethod
            def SMTP_SSL(*args, **kwargs):
                raise RuntimeError("smtp down")

        monkeypatch.setenv("SMTP_USE_SSL", "true")
        monkeypatch.setitem(__import__("sys").modules, "smtplib", DummySmtplib)

        out = send_test_notification()
        assert out["smtp"].startswith("error:")
