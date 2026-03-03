import json
from pathlib import Path

import monitor_instagram.extractors.anonyig as anonyig


def test_extract_items_from_payload_ok():
    payload_path = Path(__file__).parent / "fixtures" / "providers" / "anonyig_story_payload_ok.json"
    payload = json.loads(payload_path.read_text(encoding="utf-8"))
    items = anonyig._extract_items_from_anonyig_story_payload(payload, "SomeUser")
    assert len(items) == 2
    urls = {item["download_url"] for item in items}
    assert "https://cdn.example.com/story1.mp4" in urls
    assert "https://cdn.example.com/story2.jpg" in urls
    # fingerprints deduped
    assert len({item["media_fingerprint"] for item in items}) == 2


def test_extract_items_from_payload_ignores_missing_media():
    payload = {"result": [{"pk": "x"}, {"image_versions2": {"candidates": []}}]}
    items = anonyig._extract_items_from_anonyig_story_payload(payload, "user")
    assert items == []


def test_extract_error_message():
    msg = anonyig._extract_error_message_from_anonyig_payload({"error": "not found"})
    assert msg == "not found"
    assert anonyig._extract_error_message_from_anonyig_payload({"detail": ""}) is None


def test_fingerprint_from_url_and_dedupe():
    payload = {
        "result": [
            {"pk": "1", "video_versions": [{"url": "https://cdn.example.com/v1.mp4"}]},
            {"pk": "1", "video_versions": [{"url": "https://cdn.example.com/v1.mp4"}]},
        ]
    }
    items = anonyig._extract_items_from_anonyig_story_payload(payload, "u")
    assert len(items) == 1
    assert items[0]["media_fingerprint"].startswith("pk:")


def test_extract_items_anonyig_playwright_wraps_diagnostic(monkeypatch):
    called = {"value": False}

    def fake_diag(**kwargs):
        called["value"] = True
        return ([], "err")

    monkeypatch.setattr(anonyig, "extract_items_anonyig_playwright_diagnostic", fake_diag)
    items = anonyig.extract_items_anonyig_playwright(username="u", category="stories", headless=True, timeout_ms=1000)
    assert items == []
    assert called["value"] is True
