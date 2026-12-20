from datetime import datetime, timezone

from monitor_instagram.config_runtime import normalize_provider_preference
from monitor_instagram.extractors.sssinstagram import (
    _check_sssinstagram_user_info,
    _parse_sssinstagram_posts,
    _parse_sssinstagram_stories,
)
from monitor_instagram.posts_runtime import extract_post_items


def test_parse_sssinstagram_stories_extracts_video_and_image() -> None:
    payload = {
        "result": {
            "items": [
                {
                    "id": "101",
                    "type": "video",
                    "url": "https://instagram.fna.fbcdn.net/v/story_1.mp4",
                    "thumbnailUrl": "https://instagram.fna.fbcdn.net/v/thumb_1.jpg",
                },
                {
                    "id": "102",
                    "type": "image",
                    "urlDownloadable": "https://media.sssinstagram.com/get?uri=https%3A%2F%2Fcdn.example%2F2.jpg",
                },
            ]
        }
    }

    items, error = _parse_sssinstagram_stories(payload, "bruno_perini")

    assert error is None
    assert len(items) == 2
    assert items[0]["provider"] == "sssinstagram"
    assert items[0]["source"] == "sssinstagram_api_stories"
    assert items[0]["story_pk"] == "101"
    assert items[0]["media_type"] == "video"
    assert items[1]["story_pk"] == "102"
    assert items[1]["media_type"] == "image"


def test_parse_sssinstagram_stories_handles_empty_items() -> None:
    items, error = _parse_sssinstagram_stories({"result": {"items": []}}, "alice")
    assert items == []
    assert error is None


def test_check_sssinstagram_user_info_classifies_not_found_and_private() -> None:
    err_nf = _check_sssinstagram_user_info({"userInfo": {"result": None}}, "ghost")
    assert err_nf is not None and "error=not_found" in err_nf

    err_pr = _check_sssinstagram_user_info({"userInfo": {"result": {"isPrivate": True}}}, "locked")
    assert err_pr is not None and "error=private" in err_pr


def test_parse_sssinstagram_posts_expands_carousel_and_filters_lookback() -> None:
    now = datetime(2026, 12, 20, 12, 0, 0, tzinfo=timezone.utc)
    payload = {
        "result": {
            "items": [
                {
                    "id": "old_post",
                    "type": "image",
                    "takenAt": "2026-12-01T10:00:00Z",
                    "url": "https://scontent.cdninstagram.com/v/old.jpg",
                },
                {
                    "id": "carousel_1",
                    "type": "carousel",
                    "shortcode": "ABC123",
                    "permalink": "https://www.instagram.com/p/ABC123/",
                    "caption": "Carrossel",
                    "takenAt": "2026-12-19T15:00:00Z",
                    "owner": {"username": "alice"},
                    "coauthors": [{"username": "bob"}],
                    "media": [
                        {"type": "image", "url": "https://scontent.cdninstagram.com/v/1.jpg"},
                        {"type": "video", "url": "https://scontent.cdninstagram.com/v/2.mp4"},
                    ],
                },
            ]
        }
    }

    items, error = _parse_sssinstagram_posts(
        payload, "alice", {"lookback_days": 3, "download_unknown_date": False, "max_items_per_profile": 30}, now
    )

    assert error is None
    assert len(items) == 2
    assert [(i["post_id"], i["media_index"], i["media_type"]) for i in items] == [
        ("carousel_1", 1, "image"),
        ("carousel_1", 2, "video"),
    ]
    assert items[0]["shortcode"] == "ABC123"
    assert items[0]["owner"] == "alice"
    assert items[0]["coauthors"] == ["bob"]


def test_posts_runtime_falls_back_to_sssinstagram_on_primary_error(monkeypatch) -> None:
    sample_item = {
        "provider": "sssinstagram",
        "category": "posts",
        "username": "alice",
        "post_id": "p1",
        "media_index": 1,
        "taken_at": "2026-12-19T15:00:00Z",
        "instagram_url": "",
        "download_url": "https://scontent.cdninstagram.com/v/1.jpg",
        "media_type": "image",
        "media_fingerprint": "post:p1:1",
        "caption": "",
        "shortcode": "",
    }
    monkeypatch.setattr(
        "monitor_instagram.posts_runtime.extract_items_storynavigation_posts_api",
        lambda **kwargs: ([], "provider=storynavigation stage=posts_request error_type=ReadTimeout error=timeout"),
    )
    monkeypatch.setattr(
        "monitor_instagram.posts_runtime.extract_items_sssinstagram_posts_playwright",
        lambda **kwargs: ([sample_item], None),
    )

    items, counts, errors, statuses = extract_post_items(
        username="alice",
        cfg={"provider_preference": ["storynavigation", "sssinstagram"], "posts": {"lookback_days": 3}},
        timeout_ms=10000,
    )

    assert len(items) == 1
    assert counts == {"storynavigation": 0, "sssinstagram": 1}
    assert statuses == {"storynavigation": "timeout", "sssinstagram": "ok"}
    assert len(errors) == 1


def test_normalize_provider_preference_keeps_backup_order() -> None:
    assert normalize_provider_preference(["storynavigation", "sssinstagram"]) == ["storynavigation", "sssinstagram"]
