"""Tests for reels data model, config validation, and AnonyIG parser."""

import json
from pathlib import Path

import pytest

from datetime import datetime, timedelta, timezone
from monitor_instagram.config_runtime import normalize_reels_config
from monitor_instagram.extractors.anonyig import (
    filter_anonyig_reel_items_by_config,
    parse_anonyig_reels_payload,
)
from monitor_instagram.reels import (
    build_reel_media_filename,
    build_reel_metadata,
    build_reel_metadata_filename,
)

FIXTURE = Path(__file__).parent / "fixtures" / "providers" / "anonyig_reels_payload.json"


def test_normalize_reels_config_defaults_and_blocks_backfill() -> None:
    cfg = normalize_reels_config({"enabled": True, "lookback_days": 7})
    assert cfg["enabled"] is True
    assert cfg["lookback_days"] == 7
    assert cfg["max_pages"] == 1
    assert cfg["download_unknown_date"] is False

    with pytest.raises(ValueError, match="backfill"):
        normalize_reels_config({"enabled": True, "since": "2026-01-01"})

    with pytest.raises(ValueError, match=r"reels\.lookback_days"):
        normalize_reels_config({"enabled": True, "lookback_days": 99})


def test_parse_anonyig_reels_payload_fixture() -> None:
    payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
    items = parse_anonyig_reels_payload(payload, "alice", download_unknown_date=False)
    assert len(items) == 1
    item = items[0]
    assert item["reel_id"] == "reel_101"
    assert item["shortcode"] == "REEL_ABC123"
    assert item["category"] == "reels"
    assert item["media_type"] == "video"
    assert item["owner"] == "alice"
    assert item["coauthors"] == ["bob"]
    assert item["authors"] == ["alice", "bob"]
    assert item["instagram_url"] == "https://www.instagram.com/reel/REEL_ABC123/"

    with_unknown = parse_anonyig_reels_payload(payload, "alice", download_unknown_date=True)
    assert len(with_unknown) == 2


def test_reel_filenames_and_metadata() -> None:
    assert build_reel_media_filename("alice", "101", "mp4") == "alice_reels_101.mp4"
    assert build_reel_metadata_filename("alice", "101") == "alice_reels_101.json"
    payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
    item = parse_anonyig_reels_payload(payload, "alice")[0]
    meta = build_reel_metadata(item, filename="alice_reels_reel_101.mp4", status="downloaded")
    assert meta["category"] == "reels"
    assert meta["status"] == "downloaded"
    assert meta["authors"] == ["alice", "bob"]

    with pytest.raises(ValueError, match="status invalid"):
        build_reel_metadata(item, filename="", status="weird")


def test_filter_anonyig_reel_items_enforces_lookback() -> None:
    now = datetime.now(timezone.utc)
    recent_iso = (now - timedelta(days=1)).isoformat().replace("+00:00", "Z")
    old_iso = (now - timedelta(days=10)).isoformat().replace("+00:00", "Z")
    base = json.loads(FIXTURE.read_text(encoding="utf-8"))
    item = parse_anonyig_reels_payload(base, "alice")[0]
    recent = {**item, "reel_id": "r_new", "media_fingerprint": "reel:r_new", "taken_at": recent_iso}
    old = {**item, "reel_id": "r_old", "media_fingerprint": "reel:r_old", "taken_at": old_iso}

    filtered = filter_anonyig_reel_items_by_config(
        [recent, old], {"lookback_days": 3, "download_unknown_date": False, "max_items_per_profile": 10}
    )
    assert [it["reel_id"] for it in filtered] == ["r_new"]
