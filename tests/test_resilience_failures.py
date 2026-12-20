import os
from pathlib import Path

import pytest
import requests

import monitor_instagram.download as download
from monitor_instagram.extractors import instasaved as instasaved_extractor
from monitor_instagram.state_store import exclusive_lock, load_seen_keys


class _FakeResponse:
    def __init__(self, status_code: int, *, headers: dict | None = None, chunks: list[bytes] | None = None, text: str = "", url: str = ""):
        self.status_code = status_code
        self.headers = headers or {}
        self._chunks = chunks or []
        self.text = text
        self.url = url or "https://example.com/file"

    def iter_content(self, _chunk_size: int):
        for chunk in self._chunks:
            yield chunk

    def close(self):
        return None


def test_download_file_retries_and_succeeds(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    class FakeSession:
        def __init__(self):
            self.calls = 0

        def get(self, url, **_kwargs):
            self.calls += 1
            if self.calls == 1:
                return _FakeResponse(502, headers={"content-type": "application/octet-stream"}, url=url)
            return _FakeResponse(
                200,
                headers={"content-type": "application/octet-stream"},
                chunks=[b"x" * 2048],
                url=url,
            )

        def close(self):
            return None

    fake = FakeSession()
    monkeypatch.setattr(download.requests, "Session", lambda: fake)
    monkeypatch.setattr(download.time, "sleep", lambda _s: None)

    ok = download.download_file(
        "https://scontent.cdninstagram.com/v/t51.82787-15/123.jpg",
        str(tmp_path),
        "file.jpg",
        timeout_s=1,
        retries=2,
    )

    assert ok is True
    assert fake.calls == 2
    assert (tmp_path / "file.jpg").exists()
    assert (tmp_path / "file.jpg").stat().st_size >= 1024


def test_download_file_returns_false_on_repeated_timeout(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    class FakeSession:
        def __init__(self):
            self.calls = 0

        def get(self, _url, **_kwargs):
            self.calls += 1
            raise requests.Timeout("timeout controlado")

        def close(self):
            return None

    fake = FakeSession()
    monkeypatch.setattr(download.requests, "Session", lambda: fake)
    monkeypatch.setattr(download.time, "sleep", lambda _s: None)

    ok = download.download_file(
        "https://scontent.cdninstagram.com/v/t51.82787-15/123.jpg",
        str(tmp_path),
        "file.jpg",
        timeout_s=1,
        retries=3,
    )

    assert ok is False
    assert fake.calls == 3


def test_instasaved_extract_retries_on_request_exception(monkeypatch: pytest.MonkeyPatch):
    class FakeSession:
        def __init__(self):
            self.calls = 0

        def get(self, *_args, **_kwargs):
            self.calls += 1
            raise requests.Timeout("timeout controlado")

    fake = FakeSession()
    monkeypatch.setattr(instasaved_extractor.requests, "Session", lambda: fake)
    monkeypatch.setattr(instasaved_extractor.time, "sleep", lambda _s: None)

    items, error = instasaved_extractor.extract_items_instasaved_stories_api(
        username="example_profile",
        timeout_s=1,
        retries=3,
    )

    assert items == []
    assert isinstance(error, str) and "stage=landing_request" in error
    assert "error_type=Timeout" in error
    assert "error=timeout" in error
    assert fake.calls == 3


def test_instasaved_distinguishes_removed_profile_from_technical_failure():
    items, error = instasaved_extractor._extract_items_from_instasaved_story_payload(
        {"error": "Profile not found"},
        "removed_profile",
    )

    assert items == []
    assert "stage=payload" in (error or "")
    assert "error_type=ProfileNotFound" in (error or "")
    assert "error=not_found" in (error or "")


def test_instasaved_payload_message_reports_expected_shape():
    message = instasaved_extractor._extract_instasaved_payload_message({"unexpected": True})

    assert "unexpected" in message
    assert "expected medias list" in message


def test_instasaved_payload_failure_reports_invalid_payload():
    error = instasaved_extractor._classify_instasaved_payload_failure(["unexpected"])

    assert "error_type=InvalidPayload" in error
    assert "error=provider_error" in error


def test_load_seen_keys_recovers_from_corrupted_state(tmp_path: Path):
    seen_path = tmp_path / "seen.json"
    seen_path.write_text("{ this is not valid json", encoding="utf-8")

    loaded = load_seen_keys(seen_path)

    assert loaded == set()
    assert not seen_path.exists()
    backups = list(tmp_path.glob("seen.json.corrupt.*"))
    assert backups, "backup de estado corrompido nao foi criado"


def test_exclusive_lock_removes_stale_lock(tmp_path: Path):
    lock_path = tmp_path / ".stories_downloader.lock"
    lock_path.write_text("{}", encoding="utf-8")
    old_ts = int(lock_path.stat().st_mtime) - 3600
    os.utime(lock_path, (old_ts, old_ts))

    with exclusive_lock(lock_path, stale_minutes=1):
        assert lock_path.exists()

    assert not lock_path.exists()


def test_exclusive_lock_raises_when_recent_lock_exists(tmp_path: Path):
    lock_path = tmp_path / ".stories_downloader.lock"
    lock_path.write_text("{}", encoding="utf-8")

    with pytest.raises(RuntimeError):
        with exclusive_lock(lock_path, stale_minutes=10):
            pass
