"""Tests for reels runtime pipeline and dedupe."""

from pathlib import Path

from monitor_instagram import reels_runtime
from monitor_instagram.config_runtime import DEFAULT_REELS_CONFIG


def _sample_reel() -> dict[str, object]:
    return {
        "provider": "anonyig",
        "category": "reels",
        "username": "alice",
        "reel_id": "reel_55",
        "taken_at": "2026-12-20T12:00:00Z",
        "instagram_url": "https://www.instagram.com/reel/R55/",
        "download_url": "https://cdn.example.com/reel_55.mp4",
        "media_type": "video",
        "media_fingerprint": "reel:reel_55",
        "caption": "Hello reel",
        "shortcode": "R55",
        "owner": "alice",
        "coauthors": [],
        "authors": ["alice"],
    }


def test_process_reels_profile_downloads_and_dedupes(tmp_path: Path, monkeypatch) -> None:
    sample = _sample_reel()
    monkeypatch.setattr(
        reels_runtime,
        "extract_items_anonyig_reels_playwright_diagnostic",
        lambda **kwargs: ([sample], None),
    )
    downloads: list[str] = []

    def fake_download(url: str, folder: str, filename: str, timeout_s: int, retries: int) -> bool:
        dest = Path(folder) / filename
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"x" * 1024)
        downloads.append(str(dest))
        return True

    cfg = {"reels": dict(DEFAULT_REELS_CONFIG, enabled=True), "provider_preference": ["anonyig"], "headless": True}
    first = reels_runtime.process_reels_profile(
        username="alice",
        cfg=cfg,
        state_dir=tmp_path / "state",
        output_dir=tmp_path / "downloads",
        timeout_ms=10000,
        download_timeout_s=10,
        download_retries=1,
        download_file=fake_download,
    )
    assert first.extracted == 1
    assert first.downloaded_reels == 1
    assert first.skipped_seen == 0
    assert (tmp_path / "downloads" / "alice" / "reels" / "2026-12-20" / "alice_reels_reel_55.json").is_file()

    second = reels_runtime.process_reels_profile(
        username="alice",
        cfg=cfg,
        state_dir=tmp_path / "state",
        output_dir=tmp_path / "downloads",
        timeout_ms=10000,
        download_timeout_s=10,
        download_retries=1,
        download_file=fake_download,
    )
    assert second.downloaded_reels == 0
    assert second.skipped_seen == 1
    assert len(downloads) == 1


def test_process_reels_profile_classifica_erro_provider(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(
        reels_runtime,
        "extract_items_anonyig_reels_playwright_diagnostic",
        lambda **kwargs: ([], "anonyig timeout"),
    )
    cfg = {"reels": dict(DEFAULT_REELS_CONFIG, enabled=True), "provider_preference": ["anonyig"], "headless": True}
    stats = reels_runtime.process_reels_profile(
        username="alice",
        cfg=cfg,
        state_dir=tmp_path / "state",
        output_dir=tmp_path / "downloads",
        timeout_ms=10000,
        download_timeout_s=10,
        download_retries=1,
        download_file=lambda *a: True,
    )
    assert stats.profile_status == "provider_issue"
    assert stats.provider_statuses == {"anonyig": "timeout"}
