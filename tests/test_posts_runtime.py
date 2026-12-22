import json
from pathlib import Path
from types import SimpleNamespace

import pytest
import monitor_instagram.posts_runtime as posts_runtime
from monitor_instagram.state_store import load_seen_keys, save_seen_keys


def _post_item(post_id: str, media_index: int = 1, media_type: str = "image") -> dict:
    extension = "mp4" if media_type == "video" else "jpg"
    return {
        "provider": "anonyig",
        "category": "posts",
        "username": "alice",
        "post_id": post_id,
        "media_index": media_index,
        "taken_at": "2026-05-22T10:00:00Z",
        "instagram_url": "https://www.instagram.com/p/ABC/",
        "download_url": f"https://cdn.example.com/{post_id}-{media_index}.{extension}",
        "media_type": media_type,
        "media_fingerprint": f"post:{post_id}:{media_index}",
        "caption": "caption",
        "shortcode": "ABC",
    }


def _cfg() -> dict:
    return {
        "posts": {"enabled": True, "lookback_days": 3, "max_pages": 1, "max_items_per_profile": 10},
        "headless": True,
    }


class FakePostExtractor:
    def __init__(self, items: list[dict]):
        self.items = items

    def __call__(self, **_kwargs):
        return self.items, None


class FakePostDownloader:
    def __init__(self, result: bool = True):
        self.result = result
        self.calls: list[tuple[str, str, str]] = []

    def __call__(self, url: str, folder: str, filename: str, timeout_s: int, retries: int) -> bool:
        self.calls.append((url, folder, filename))
        if not self.result:
            return False
        path = Path(folder) / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x" * 2048)
        return True


def test_process_posts_profile_downloads_media_and_writes_metadata(tmp_path: Path, monkeypatch):
    extractor = FakePostExtractor([_post_item("123"), _post_item("123", 2, "video")])
    downloader = FakePostDownloader()
    monkeypatch.setattr(posts_runtime, "extract_items_anonyig_posts_playwright_diagnostic", extractor)

    stats = posts_runtime.process_posts_profile(
        username="alice",
        cfg=_cfg(),
        state_dir=tmp_path / "state",
        output_dir=tmp_path / "downloads",
        timeout_ms=1000,
        download_timeout_s=5,
        download_retries=1,
        download_file=downloader,
    )

    metadata_path = tmp_path / "downloads" / "alice" / "posts" / "2026-05-22" / "alice_posts_123.json"
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    assert stats.downloaded_posts == 1
    assert stats.downloaded_media == 2
    assert [entry["status"] for entry in metadata["media"]] == ["downloaded", "downloaded"]
    assert load_seen_keys(tmp_path / "state" / "alice_posts_seen.json")


def test_process_posts_profile_skips_seen_media(tmp_path: Path, monkeypatch):
    item = _post_item("123")
    extractor = FakePostExtractor([item])
    downloader = FakePostDownloader()
    monkeypatch.setattr(posts_runtime, "extract_items_anonyig_posts_playwright_diagnostic", extractor)

    for _index in range(2):
        stats = posts_runtime.process_posts_profile(
            username="alice",
            cfg=_cfg(),
            state_dir=tmp_path / "state",
            output_dir=tmp_path / "downloads",
            timeout_ms=1000,
            download_timeout_s=5,
            download_retries=1,
            download_file=downloader,
        )

    assert stats.skipped_seen == 1
    assert len(downloader.calls) == 1


def test_process_posts_profile_records_failed_download(tmp_path: Path, monkeypatch):
    extractor = FakePostExtractor([_post_item("123")])
    downloader = FakePostDownloader(result=False)
    monkeypatch.setattr(posts_runtime, "extract_items_anonyig_posts_playwright_diagnostic", extractor)

    stats = posts_runtime.process_posts_profile(
        username="alice",
        cfg=_cfg(),
        state_dir=tmp_path / "state",
        output_dir=tmp_path / "downloads",
        timeout_ms=1000,
        download_timeout_s=5,
        download_retries=1,
        download_file=downloader,
    )

    assert stats.failed_downloads == 1
    assert stats.downloaded_media == 0


def test_process_posts_profile_retries_zero_byte_existing_file(tmp_path: Path, monkeypatch):
    item = _post_item("123")
    extractor = FakePostExtractor([item])
    downloader = FakePostDownloader()
    monkeypatch.setattr(posts_runtime, "extract_items_anonyig_posts_playwright_diagnostic", extractor)

    folder = tmp_path / "downloads" / "alice" / "posts" / "2026-05-22"
    folder.mkdir(parents=True)
    (folder / "alice_posts_123_1.jpg").write_bytes(b"")
    state_path = tmp_path / "state" / "alice_posts_seen.json"
    save_seen_keys(state_path, set(posts_runtime._build_post_dedupe_keys(item, item["download_url"])))

    stats = posts_runtime.process_posts_profile(
        username="alice",
        cfg=_cfg(),
        state_dir=tmp_path / "state",
        output_dir=tmp_path / "downloads",
        timeout_ms=1000,
        download_timeout_s=5,
        download_retries=1,
        download_file=downloader,
    )

    assert stats.downloaded_media == 1
    assert stats.skipped_seen == 0
    assert len(downloader.calls) == 1


def test_ensure_posts_free_space_rejects_low_disk(tmp_path: Path, monkeypatch):
    monkeypatch.setattr("monitor_instagram.download.shutil.disk_usage", lambda _path: SimpleNamespace(free=1))

    with pytest.raises(RuntimeError, match="Expected at least"):
        posts_runtime.ensure_posts_free_space(tmp_path / "downloads", {"max_items_per_profile": 10})
