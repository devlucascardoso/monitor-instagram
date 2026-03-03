import monitor_instagram.alerts as alerts


def test_is_within_quiet_hours_wrap_and_equal():
    # wrap-around window (23 -> 7)
    assert alerts.is_within_quiet_hours(enabled=True, start_hour=23, end_hour=7, current_hour=0) is True
    assert alerts.is_within_quiet_hours(enabled=True, start_hour=23, end_hour=7, current_hour=12) is False
    # start == end => disabled
    assert alerts.is_within_quiet_hours(enabled=True, start_hour=8, end_hour=8, current_hour=8) is False


def test_normalize_severity_invalids():
    assert alerts.normalize_severity("INVALID", default="warning") == "warning"
    assert alerts.normalize_severity(None, default="info") == "info"


def test_build_aggregated_alert_payload_critical_with_debug():
    payload = alerts.build_aggregated_alert_payload(
        [
            {"severity": "info"},
            {"severity": "critical"},
        ],
        language="en-US",
        include_debug=True,
    )
    assert payload["severity"] == "critical"
    assert payload["subject"].startswith("[stories-job][critical]")
    assert payload["event_count"] == 2
