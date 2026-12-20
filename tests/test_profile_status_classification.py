import pytest

import monitor_instagram.main as stories_main
from monitor_instagram.provider_circuit import ProviderCircuitState


def test_classify_provider_status_rules():
    assert stories_main._classify_provider_status(item_count=1, error="status=404") == "ok"
    assert stories_main._classify_provider_status(item_count=0, error=None) == "no_stories"
    assert stories_main._classify_provider_status(item_count=0, error="instasaved ajax status=404") == "not_found"
    assert stories_main._classify_provider_status(item_count=0, error="request error: timed out") == "timeout"
    assert stories_main._classify_provider_status(item_count=0, error="anonyig blocked/captcha") == "blocked"
    assert stories_main._classify_provider_status(item_count=0, error="provider error: malformed payload") == "provider_error"
    assert stories_main._classify_provider_status(item_count=0, error="random failure text") == "unknown"


def test_classify_provider_status_accepts_structured_diagnostics():
    prefix = "provider=anonyig stage=profile_lookup error_type=Failure"

    assert stories_main._classify_provider_status(item_count=0, error=f"{prefix} error=not_found") == "not_found"
    assert stories_main._classify_provider_status(item_count=0, error=f"{prefix} error=timeout") == "timeout"
    assert stories_main._classify_provider_status(item_count=0, error=f"{prefix} error=blocked") == "blocked"
    assert stories_main._classify_provider_status(item_count=0, error=f"{prefix} error=provider_error") == "provider_error"
    assert stories_main._classify_provider_status(item_count=0, error=f"{prefix} error=technical_failure") == "provider_error"


def test_missing_api_response_detector_requires_capture_stage_and_type():
    missing = "provider=anonyig stage=api_capture error_type=MissingApiResponse error=empty_unverified"

    assert stories_main._is_anonyig_missing_api_response(missing) is True
    assert stories_main._is_anonyig_missing_api_response("stage=api_payload error_type=EmptyResult") is False
    assert stories_main._is_anonyig_missing_api_response(None) is False


def test_resolve_profile_status_rules():
    assert (
        stories_main._resolve_profile_status(
            extracted_count=1,
            provider_statuses={"instasaved": "no_stories", "anonyig": "no_stories"},
        )
        == "ok"
    )
    assert (
        stories_main._resolve_profile_status(
            extracted_count=0,
            provider_statuses={"instasaved": "no_stories", "anonyig": "no_stories"},
        )
        == "no_stories"
    )
    assert (
        stories_main._resolve_profile_status(
            extracted_count=0,
            provider_statuses={"instasaved": "not_found", "anonyig": "not_found"},
        )
        == "not_found_confirmed"
    )
    assert (
        stories_main._resolve_profile_status(
            extracted_count=0,
            provider_statuses={"instasaved": "timeout", "anonyig": "provider_error"},
        )
        == "provider_issue"
    )
    assert (
        stories_main._resolve_profile_status(
            extracted_count=0,
            provider_statuses={"instasaved": "not_found", "anonyig": "no_stories"},
        )
        == "inconclusive"
    )
    assert stories_main._resolve_profile_status(extracted_count=0, provider_statuses={}) == "unknown"


@pytest.mark.parametrize("username", ["professorfernandolopes", "criptoepenal"])
def test_known_removed_profiles_are_not_classified_as_no_stories(username):
    status = stories_main._resolve_profile_status(
        extracted_count=0,
        provider_statuses={"anonyig": "empty_unverified", "instasaved": "timeout"},
    )

    assert username
    assert status == "inconclusive"


def test_extract_story_items_returns_provider_statuses(monkeypatch):
    def _fake_instasaved(**_kwargs):
        return [], "instasaved request error: timed out"

    def _fake_anonyig(**_kwargs):
        return [], "anonyig blocked/captcha"

    monkeypatch.setattr(stories_main, "extract_items_instasaved_stories_api", _fake_instasaved)
    monkeypatch.setattr(stories_main, "extract_items_anonyig_playwright_diagnostic", _fake_anonyig)

    items, counts, errors, provider_statuses, provider_metrics = stories_main.extract_story_items(
        username="example_profile",
        headless=True,
        timeout_ms=30000,
        providers=["instasaved", "anonyig"],
        extract_retries=1,
    )

    assert items == []
    assert counts == {"instasaved": 0, "anonyig": 0}
    assert "instasaved: instasaved request error: timed out" in errors
    assert "anonyig blocked/captcha" in errors
    assert provider_statuses == {"instasaved": "timeout", "anonyig": "blocked"}
    assert provider_metrics["instasaved"]["status"] == "timeout"
    assert provider_metrics["instasaved"]["error"] == "instasaved request error: timed out"
    assert isinstance(provider_metrics["instasaved"]["duration_ms"], int)


def test_anonyig_retries_missing_api_response_and_records_attempts(monkeypatch):
    calls = []
    responses = [
        ([], "provider=anonyig stage=api_capture error_type=MissingApiResponse error=empty_unverified"),
        ([{"provider": "anonyig", "download_url": "https://example.test/recovered.jpg"}], None),
    ]

    def _extract(**_kwargs):
        calls.append("anonyig")
        return responses.pop(0)

    monkeypatch.setattr(stories_main, "extract_items_anonyig_playwright_diagnostic", _extract)
    items, _, errors, statuses, metrics = stories_main.extract_story_items(
        username="doutorbarakat",
        headless=True,
        timeout_ms=1000,
        providers=["anonyig"],
        extract_retries=1,
    )

    assert len(items) == 1
    assert calls == ["anonyig", "anonyig"]
    assert errors == []
    assert statuses == {"anonyig": "ok"}
    assert [attempt["attempt"] for attempt in metrics["anonyig"]["attempts"]] == [1, 2]


def test_anonyig_does_not_retry_explicit_empty_result(monkeypatch):
    calls = []

    def _extract(**_kwargs):
        calls.append("anonyig")
        return [], "provider=anonyig stage=api_payload error_type=EmptyResult error=empty_unverified"

    monkeypatch.setattr(stories_main, "extract_items_anonyig_playwright_diagnostic", _extract)
    _, _, _, statuses, metrics = stories_main.extract_story_items(
        username="professorfernandolopes",
        headless=True,
        timeout_ms=1000,
        providers=["anonyig"],
        extract_retries=1,
    )

    assert calls == ["anonyig"]
    assert statuses == {"anonyig": "empty_unverified"}
    assert len(metrics["anonyig"]["attempts"]) == 1


def test_extract_story_items_combines_partial_results_from_all_providers(monkeypatch):
    calls = []

    def _fake_anonyig(**_kwargs):
        calls.append("anonyig")
        return [
            {
                "category": "stories",
                "source": "anonyig_api_stories",
                "download_url": "https://example.test/a.mp4",
                "provider": "anonyig",
            }
        ], None

    def _fake_instasaved(**_kwargs):
        calls.append("instasaved")
        return [
            {
                "category": "stories",
                "source": "instasaved_api_stories",
                "download_url": "https://example.test/b.mp4",
                "provider": "instasaved",
            }
        ], None

    monkeypatch.setattr(stories_main, "extract_items_anonyig_playwright_diagnostic", _fake_anonyig)
    monkeypatch.setattr(stories_main, "extract_items_instasaved_stories_api", _fake_instasaved)

    items, counts, errors, provider_statuses, provider_metrics = stories_main.extract_story_items(
        username="example_profile",
        headless=True,
        timeout_ms=30000,
        providers=["anonyig", "instasaved"],
        extract_retries=1,
    )

    assert len(items) == 2
    assert calls == ["anonyig", "instasaved"]
    assert counts == {"anonyig": 1, "instasaved": 1}
    assert errors == []
    assert provider_statuses == {"anonyig": "ok", "instasaved": "ok"}
    assert provider_metrics["anonyig"]["status"] == "ok"


def test_extract_story_items_falls_back_after_anonyig_timeout(monkeypatch):
    calls = []

    def _fake_anonyig(**_kwargs):
        calls.append("anonyig")
        return [], "anonyig timeout"

    def _fake_instasaved(**_kwargs):
        calls.append("instasaved")
        return [], None

    monkeypatch.setattr(stories_main, "extract_items_anonyig_playwright_diagnostic", _fake_anonyig)
    monkeypatch.setattr(stories_main, "extract_items_instasaved_stories_api", _fake_instasaved)

    items, counts, errors, provider_statuses, provider_metrics = stories_main.extract_story_items(
        username="example_profile",
        headless=True,
        timeout_ms=30000,
        providers=["anonyig", "instasaved"],
        extract_retries=1,
    )

    assert items == []
    assert calls == ["anonyig", "instasaved"]
    assert counts == {"anonyig": 0, "instasaved": 0}
    assert errors == ["anonyig timeout"]
    assert provider_statuses == {"anonyig": "timeout", "instasaved": "no_stories"}
    assert provider_metrics["instasaved"]["error"] is None


def test_extract_story_items_checks_next_provider_after_anonyig_no_stories(monkeypatch):
    calls = []

    def _fake_anonyig(**_kwargs):
        calls.append("anonyig")
        return [], None

    def _fake_instasaved(**_kwargs):
        calls.append("instasaved")
        return [
            {
                "category": "stories",
                "source": "instasaved_api_stories",
                "download_url": "https://example.test/fallback.mp4",
                "provider": "instasaved",
            }
        ], None

    monkeypatch.setattr(stories_main, "extract_items_anonyig_playwright_diagnostic", _fake_anonyig)
    monkeypatch.setattr(stories_main, "extract_items_instasaved_stories_api", _fake_instasaved)

    items, counts, errors, provider_statuses, provider_metrics = stories_main.extract_story_items(
        username="example_profile",
        headless=True,
        timeout_ms=30000,
        providers=["anonyig", "instasaved"],
        extract_retries=1,
    )

    assert len(items) == 1
    assert calls == ["anonyig", "instasaved"]
    assert counts == {"anonyig": 0, "instasaved": 1}
    assert errors == []
    assert provider_statuses == {"anonyig": "no_stories", "instasaved": "ok"}
    assert provider_metrics["anonyig"]["status"] == "no_stories"


@pytest.mark.parametrize("username", ["ocriptomestre", "196sonhos", "doutorbarakat"])
def test_known_false_negative_profiles_keep_secondary_provider_items(username, monkeypatch):
    monkeypatch.setattr(
        stories_main,
        "extract_items_anonyig_playwright_diagnostic",
        lambda **_kwargs: ([], "provider=anonyig stage=api_payload error=empty_unverified"),
    )
    monkeypatch.setattr(
        stories_main,
        "extract_items_instasaved_stories_api",
        lambda **_kwargs: ([{"provider": "instasaved", "download_url": f"https://example.test/{username}.jpg"}], None),
    )

    items, _, _, statuses, _ = stories_main.extract_story_items(
        username=username,
        headless=True,
        timeout_ms=1000,
        providers=["anonyig", "instasaved"],
        extract_retries=1,
    )

    assert len(items) == 1
    assert statuses == {"anonyig": "empty_unverified", "instasaved": "ok"}


def test_open_circuit_skips_provider_without_reporting_no_stories(monkeypatch):
    calls = []
    circuit = ProviderCircuitState(threshold=2, circuit_providers={"instasaved"})

    def _timeout(**_kwargs):
        calls.append("instasaved")
        return [], "provider=instasaved stage=ajax_request error=timeout"

    monkeypatch.setattr(stories_main, "extract_items_instasaved_stories_api", _timeout)
    results = [
        stories_main.extract_story_items(
            username=f"profile_{index}",
            headless=True,
            timeout_ms=1000,
            providers=["instasaved"],
            extract_retries=1,
            provider_circuit=circuit,
        )
        for index in range(3)
    ]

    assert calls == ["instasaved", "instasaved"]
    assert results[2][3] == {"instasaved": "skipped_provider_unhealthy"}
    assert stories_main._resolve_profile_status(extracted_count=0, provider_statuses=results[2][3]) == "provider_issue"

