import contextlib
from pathlib import Path

import monitor_instagram.main as stories_main
from monitor_instagram.state_store import load_seen_keys


def test_append_only_seen_and_no_local_deletion_when_story_disappears(tmp_path: Path, monkeypatch):
    output_dir = tmp_path / "downloads"
    state_dir = tmp_path / "state"
    log_dir = tmp_path / "logs"

    cfg = {
        "categories": ["stories"],
        "profiles": ["example_profile"],
        "headless": True,
        "timeouts": {
            "page_load_ms": 1000,
            "download_ms": 1000,
            "download_retries": 1,
            "extract_retries": 1,
        },
        "provider_preference": ["instasaved", "anonyig"],
        "output_dir": str(output_dir),
        "state_dir": str(state_dir),
        "log_dir": str(log_dir),
        "operational": {
            "lock_file": ".stories_downloader.lock",
            "lock_stale_minutes": 5,
        },
    }

    monkeypatch.setattr(stories_main, "load_config", lambda _path: cfg)

    def _ensure_dirs(_cfg):
        output_dir.mkdir(parents=True, exist_ok=True)
        state_dir.mkdir(parents=True, exist_ok=True)
        log_dir.mkdir(parents=True, exist_ok=True)

    monkeypatch.setattr(stories_main, "ensure_project_dirs", _ensure_dirs)
    monkeypatch.setattr(stories_main, "configure_logging", lambda *_args, **_kwargs: log_dir / "run.log")
    monkeypatch.setattr(stories_main, "write_run_report", lambda *_args, **_kwargs: log_dir / "report.json")
    monkeypatch.setattr(stories_main, "exclusive_lock", lambda *_args, **_kwargs: contextlib.nullcontext())

    def _fake_download(url: str, folder: str, filename: str, timeout_s: int = 30, retries: int = 4) -> bool:
        _ = (url, timeout_s, retries)
        path = Path(folder) / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x" * 2048)
        return True

    monkeypatch.setattr(stories_main, "download_file", _fake_download)

    runs = [
        (
            [
                {
                    "provider": "instasaved",
                    "category": "stories",
                    "source": "instasaved_api_stories",
                    "username": "example_profile",
                    "download_url": "https://scontent.cdninstagram.com/v/t51.82787-15/123.jpg?ig_cache_key=MTE%3D.3-ccb7-5",
                    "media_type": "image",
                    "story_pk": "1111111111111111111",
                }
            ],
            {"instasaved": 1, "anonyig": 0},
            [],
            {"instasaved": "ok", "anonyig": "no_stories"},
            {},
        ),
        (
            [],
            {"instasaved": 0, "anonyig": 0},
            [],
            {"instasaved": "no_stories", "anonyig": "no_stories"},
            {},
        ),
    ]

    def _fake_extract_story_items(**_kwargs):
        return runs.pop(0)

    monkeypatch.setattr(stories_main, "extract_story_items", _fake_extract_story_items)

    assert stories_main.main() == 0

    seen_path = state_dir / "example_profile_stories_seen.json"
    seen_after_first_run = load_seen_keys(seen_path)
    assert seen_after_first_run, "esperado ao menos uma chave no estado seen apos download"

    preexisting_local_file = output_dir / "example_profile" / "stories" / "manual_snapshot.jpg"
    preexisting_local_file.parent.mkdir(parents=True, exist_ok=True)
    preexisting_local_file.write_bytes(b"already-here")

    assert stories_main.main() == 0

    seen_after_second_run = load_seen_keys(seen_path)
    assert seen_after_second_run == seen_after_first_run
    assert preexisting_local_file.exists()


def test_story_flow_does_not_download_post_items(tmp_path: Path, monkeypatch):
    output_dir = tmp_path / "downloads"
    state_dir = tmp_path / "state"
    state_dir.mkdir(parents=True)

    downloaded = []

    def _fake_download(*_args, **_kwargs):
        downloaded.append(_args)
        return True

    def _fake_extract_story_items(**_kwargs):
        return (
            [
                {
                    "provider": "anonyig",
                    "category": "posts",
                    "source": "anonyig_api_posts",
                    "username": "example_profile",
                    "download_url": "https://cdn.example.test/post.mp4",
                    "media_type": "video",
                    "media_fingerprint": "post:123:1",
                }
            ],
            {"anonyig": 1},
            [],
            {"anonyig": "ok"},
            {},
        )

    monkeypatch.setattr(stories_main, "extract_story_items", _fake_extract_story_items)
    monkeypatch.setattr(stories_main, "download_file", _fake_download)
    stats = stories_main._process_profile(
        username="example_profile",
        cfg={"headless": True},
        providers=["anonyig"],
        state_dir=state_dir,
        output_dir=output_dir,
        timeout_ms=1000,
        download_timeout_s=1,
        download_retries=1,
        extract_retries=1,
    )

    assert downloaded == []
    assert stats.downloaded == 0
