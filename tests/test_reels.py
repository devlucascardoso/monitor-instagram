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


def test_parse_storynavigation_and_sssinstagram_reels_live_shapes() -> None:
    import base64
    from monitor_instagram.extractors.sssinstagram import _parse_sssinstagram_reels
    from monitor_instagram.extractors.storynavigation import _parse_storynavigation_reels

    vid_url = "https://scontent.cdninstagram.com/o1/v/t2/f2/reel_live.mp4"
    encoded = base64.b64encode(vid_url.encode("utf-8")).decode("utf-8")
    now = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)

    sn_payload = [
        {"id": "111", "type": "image", "isVideo": False, "createdTime": "20 December 2026 10:00:00", "sidecarItems": []},
        {
            "id": "222",
            "type": "video",
            "isVideo": True,
            "caption": "SN reel",
            "createdTime": "21 December 2026 10:00:00",
            "videoUrl": encoded,
            "sidecarItems": [],
        },
        {"id": "333", "type": "video", "isVideo": True, "createdTime": "21 December 2026 10:00:00", "videoUrl": encoded, "sidecarItems": [{}]},
    ]
    sn_items, sn_err = _parse_storynavigation_reels(sn_payload, "nasa", {"lookback_days": 7, "max_items_per_profile": 10}, reference_now=now)
    assert sn_err is None
    assert [i["reel_id"] for i in sn_items] == ["222"]
    assert sn_items[0]["provider"] == "storynavigation"
    assert sn_items[0]["download_url"] == vid_url

    sss_payload = {
        "result": {
            "items": [
                {"id": "p1", "productType": "feed", "takenAt": now.timestamp(), "media": [{"type": "image", "url": "https://cdn.example.com/a.jpg"}]},
                {
                    "id": "r1",
                    "productType": "clips",
                    "shortcode": "CLIP1",
                    "permalink": "https://www.instagram.com/reel/CLIP1/",
                    "takenAt": now.timestamp(),
                    "caption": "SSS clip",
                    "owner": {"username": "nasa"},
                    "media": [{"type": "video", "url": vid_url}],
                },
            ]
        }
    }
    sss_items, sss_err = _parse_sssinstagram_reels(sss_payload, "nasa", {"lookback_days": 7, "max_items_per_profile": 10}, reference_now=now)
    assert sss_err is None
    assert [i["reel_id"] for i in sss_items] == ["r1"]
    assert sss_items[0]["provider"] == "sssinstagram"
    assert sss_items[0]["instagram_url"] == "https://www.instagram.com/reel/CLIP1/"
