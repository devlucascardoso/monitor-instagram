import monitor_instagram.alerts as alerts


def test_normalize_language_defaults_and_aliases():
    assert alerts.normalize_language(None) == "pt-BR"
    assert alerts.normalize_language("PT") == "pt-BR"
    assert alerts.normalize_language("en") == "en-US"


def test_channel_severity_allows():
    assert alerts.channel_severity_allows(alert_severity="warning", channel_min_severity="info") is True
    assert alerts.channel_severity_allows(alert_severity="info", channel_min_severity="warning") is False


def test_get_alert_definition_new_stories():
    definition = alerts.get_alert_definition("NOVOS_STORIES", language="pt-BR")
    assert definition["severity"] == "info"
    assert "Novos stories" in definition["title"]


def test_build_aggregated_alert_payload_subject_lang():
    payload_pt = alerts.build_aggregated_alert_payload(
        [{"severity": "warning"}, {"severity": "info"}],
        language="pt-BR",
        include_debug=False,
    )
    payload_en = alerts.build_aggregated_alert_payload(
        [{"severity": "warning"}],
        language="en-US",
        include_debug=False,
    )
    assert payload_pt["subject"].startswith("[stories-job][warning] alertas")
    assert payload_en["subject"].startswith("[stories-job][warning] run-alerts")
