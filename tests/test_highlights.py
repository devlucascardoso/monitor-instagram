"""Tests for highlights data model, album sanitizer, config, and AnonyIG parser."""

import json
from pathlib import Path

import pytest

from monitor_instagram.config_runtime import normalize_highlights_config
from monitor_instagram.extractors.anonyig import parse_anonyig_highlights_payload
from monitor_instagram.highlights import (
    build_highlight_media_filename,
    build_highlight_metadata,
    sanitize_album_folder,
)

FIXTURE = Path(__file__).parent / "fixtures" / "providers" / "anonyig_highlights_payload.json"


def test_normalize_highlights_config_validation() -> None:
    cfg = normalize_highlights_config({"enabled": True, "max_albums_per_profile": 5, "max_items_per_profile": 20})
    assert cfg == {"enabled": True, "max_albums_per_profile": 5, "max_items_per_profile": 20}

    with pytest.raises(ValueError, match="max_albums_per_profile"):
        normalize_highlights_config({"enabled": True, "max_albums_per_profile": 99})

    with pytest.raises(ValueError, match="max_items_per_profile"):
        normalize_highlights_config({"enabled": True, "max_items_per_profile": 0})


def test_sanitize_album_folder_and_filenames() -> None:
    assert sanitize_album_folder("Viagem 2026!", "hl_10") == "viagem_2026_hl_10"
    assert sanitize_album_folder("", "HL/99") == "hl_99"
    assert build_highlight_media_filename("alice", "hl_10", "it_1", "jpg") == "alice_hl_10_it_1.jpg"
    win_safe = build_highlight_media_filename("alice", "highlight:17984567890", "334455:123", ".jpg")
    assert ":" not in win_safe
    assert win_safe == "alice_highlight_17984567890_334455_123.jpg"


def test_parse_anonyig_highlights_payload_and_metadata() -> None:
    payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
    items = parse_anonyig_highlights_payload(payload, "alice")
    assert len(items) == 2
    assert items[0]["highlight_id"] == "hl_10"
    assert items[0]["media_type"] == "image"
    assert items[1]["media_type"] == "video"
    assert items[1]["taken_at"] == ""

    meta = build_highlight_metadata(
        items,
        {
            "it_1": ("alice_hl_10_it_1.jpg", "downloaded"),
            "it_2": ("", "failed"),
        },
    )
    assert meta["title"] == "Viagem 2026!"
    assert len(meta["items"]) == 2
    assert meta["items"][0]["status"] == "downloaded"
    assert meta["items"][1]["status"] == "failed"
