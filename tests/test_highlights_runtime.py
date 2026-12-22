"""Tests for highlights runtime pipeline grouped by album and dedupe."""

import json
from pathlib import Path

from monitor_instagram import highlights_runtime
from monitor_instagram.config_runtime import DEFAULT_HIGHLIGHTS_CONFIG


def _sample_items() -> list[dict[str, object]]:
    return [
        {
            "provider": "anonyig",
            "category": "highlights",
            "username": "alice",
            "highlight_id": "hl_1",
            "title": "Favoritos!",
            "cover_url": "https://cdn.example.com/c.jpg",
            "owner": "alice",
            "item_id": "it_1",
            "taken_at": "2026-12-20T10:00:00Z",
            "download_url": "https://cdn.example.com/it_1.jpg",
            "media_type": "image",
            "media_fingerprint": "highlight:hl_1:it_1",
        }
    ]


def test_process_highlights_profile_downloads_and_dedupes(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(
        highlights_runtime,
        "extract_items_anonyig_highlights_playwright_diagnostic",
        lambda **kwargs: (_sample_items(), None),
    )
    downloads: list[str] = []

    def fake_download(url: str, folder: str, filename: str, timeout_s: int, retries: int) -> bool:
        dest = Path(folder) / filename
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"x" * 1024)
        downloads.append(str(dest))
        return True

    cfg = {"highlights": dict(DEFAULT_HIGHLIGHTS_CONFIG, enabled=True), "provider_preference": ["anonyig"], "headless": True}
    first = highlights_runtime.process_highlights_profile(
        username="alice",
        cfg=cfg,
        state_dir=tmp_path / "state",
        output_dir=tmp_path / "downloads",
        timeout_ms=10000,
        download_timeout_s=10,
        download_retries=1,
        download_file=fake_download,
    )
    assert first.downloaded_albums == 1
    assert first.downloaded_media == 1
    meta_path = tmp_path / "downloads" / "alice" / "highlights" / "favoritos_hl_1" / "highlight_metadata.json"
    assert meta_path.is_file()
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    assert meta["items"][0]["status"] == "downloaded"

    second = highlights_runtime.process_highlights_profile(
        username="alice",
        cfg=cfg,
        state_dir=tmp_path / "state",
        output_dir=tmp_path / "downloads",
        timeout_ms=10000,
        download_timeout_s=10,
        download_retries=1,
        download_file=fake_download,
    )
    assert second.downloaded_media == 0
    assert second.skipped_seen == 1
    assert len(downloads) == 1


def test_process_highlights_profile_classifica_erro_provider(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(
        highlights_runtime,
        "extract_items_anonyig_highlights_playwright_diagnostic",
        lambda **kwargs: ([], "anonyig not_found"),
    )
    cfg = {"highlights": dict(DEFAULT_HIGHLIGHTS_CONFIG, enabled=True), "provider_preference": ["anonyig"], "headless": True}
    stats = highlights_runtime.process_highlights_profile(
        username="alice",
        cfg=cfg,
        state_dir=tmp_path / "state",
        output_dir=tmp_path / "downloads",
        timeout_ms=10000,
        download_timeout_s=10,
        download_retries=1,
        download_file=lambda *a: True,
    )
    assert stats.profile_status == "not_found_confirmed"
    assert stats.provider_statuses == {"anonyig": "not_found"}
