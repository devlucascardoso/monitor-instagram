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
        return [], "instasaved ajax status=404"

    def _fake_anonyig(**_kwargs):
        return [], "anonyig blocked/captcha"

    monkeypatch.setattr(stories_main, "extract_items_instasaved_stories_api", _fake_instasaved)
    monkeypatch.setattr(stories_main, "extract_items_anonyig_playwright_diagnostic", _fake_anonyig)

    items, counts, errors, provider_statuses = stories_main.extract_story_items(
        username="example_profile",
        headless=True,
        timeout_ms=30000,
        providers=["instasaved", "anonyig"],
        extract_retries=1,
    )

    assert items == []
    assert counts == {"instasaved": 0, "anonyig": 0}
    assert "instasaved: instasaved ajax status=404" in errors
    assert "anonyig blocked/captcha" in errors
    assert provider_statuses == {"instasaved": "not_found", "anonyig": "blocked"}

