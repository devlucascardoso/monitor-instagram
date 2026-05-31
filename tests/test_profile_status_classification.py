import monitor_instagram.main as stories_main


def test_classify_provider_status_rules():
    assert stories_main._classify_provider_status(item_count=1, error="status=404") == "ok"
    assert stories_main._classify_provider_status(item_count=0, error=None) == "no_stories"
    assert stories_main._classify_provider_status(item_count=0, error="instasaved ajax status=404") == "not_found"
    assert stories_main._classify_provider_status(item_count=0, error="request error: timed out") == "timeout"
    assert stories_main._classify_provider_status(item_count=0, error="anonyig blocked/captcha") == "blocked"
    assert stories_main._classify_provider_status(item_count=0, error="provider error: malformed payload") == "provider_error"
    assert stories_main._classify_provider_status(item_count=0, error="random failure text") == "unknown"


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


def test_extract_story_items_stops_after_anonyig_ok(monkeypatch):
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
        return [], "instasaved request error: timed out"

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
    assert calls == ["anonyig"]
    assert counts == {"anonyig": 1}
    assert errors == []
    assert provider_statuses == {"anonyig": "ok"}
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


def test_extract_story_items_stops_after_anonyig_no_stories(monkeypatch):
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

    assert items == []
    assert calls == ["anonyig"]
    assert counts == {"anonyig": 0}
    assert errors == []
    assert provider_statuses == {"anonyig": "no_stories"}
    assert provider_metrics["anonyig"]["status"] == "no_stories"

