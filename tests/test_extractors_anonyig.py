import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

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


@pytest.mark.parametrize(
    ("payloads", "error_type", "error"),
    [
        ([], "MissingApiResponse", "empty_unverified"),
        ([{"result": []}], "EmptyResult", "empty_unverified"),
        ([{"unexpected": []}], "InvalidPayload", "provider_error"),
        ([{"result": [{"pk": "1"}]}], "InvalidStoryItems", "provider_error"),
    ],
)
def test_classify_anonyig_empty_payload_shapes(payloads, error_type, error):
    diagnostic = anonyig._classify_anonyig_empty_payloads(payloads)

    assert f"error_type={error_type}" in diagnostic
    assert f"error={error}" in diagnostic


def test_extract_items_from_posts_payload_handles_media_types():
    payload_path = Path(__file__).parent / "fixtures" / "providers" / "anonyig_posts_payload.json"
    payload = json.loads(payload_path.read_text(encoding="utf-8"))
    items = anonyig._extract_items_from_anonyig_posts_payload(payload, "SomeUser")

    assert len(items) == 4
    assert {item["category"] for item in items} == {"posts"}
    assert {item["post_id"] for item in items} == {"111", "222", "333"}
    assert [item["media_index"] for item in items if item["post_id"] == "333"] == [1, 2]


def test_extract_items_from_posts_payload_preserves_metadata():
    payload_path = Path(__file__).parent / "fixtures" / "providers" / "anonyig_posts_payload.json"
    payload = json.loads(payload_path.read_text(encoding="utf-8"))
    items = anonyig._extract_items_from_anonyig_posts_payload(payload, "@SomeUser")
    first = items[0]

    assert first["username"] == "SomeUser"
    assert first["caption"] == "simple image caption"
    assert first["shortcode"] == "IMG111"
    assert first["instagram_url"] == "https://www.instagram.com/p/IMG111/"
    assert first["taken_at"].endswith("Z")


def test_extract_items_from_posts_payload_preserves_collaboration_authors():
    node = {
        "__typename": "GraphVideo",
        "id": "3907306192409045003",
        "shortcode": "DY5ike7OagL",
        "taken_at_timestamp": 1770000000,
        "is_video": True,
        "video_url": "https://cdn.example.com/collab.mp4",
        "owner": {"username": "alemdacienciapodcast"},
        "coauthor_producers": [{"username": "spacetoday"}, {"username": "bruno_perini"}],
    }

    items = anonyig._extract_items_from_anonyig_post_node(node, "bruno_perini")

    assert items[0]["owner"] == "alemdacienciapodcast"
    assert items[0]["coauthors"] == ["spacetoday", "bruno_perini"]
    assert items[0]["authors"] == ["alemdacienciapodcast", "spacetoday", "bruno_perini"]


def test_extract_items_from_posts_payload_marks_pinned_sidecar():
    payload_path = Path(__file__).parent / "fixtures" / "providers" / "anonyig_posts_payload.json"
    payload = json.loads(payload_path.read_text(encoding="utf-8"))
    items = anonyig._extract_items_from_anonyig_posts_payload(payload, "user")
    sidecar_items = [item for item in items if item["post_id"] == "333"]

    assert len(sidecar_items) == 2
    assert all(item["is_pinned"] is True for item in sidecar_items)
    assert {item["media_type"] for item in sidecar_items} == {"image", "video"}


def test_extract_items_from_post_node_skips_unknown_date_by_default():
    node = {
        "__typename": "GraphImage",
        "id": "unknown-date",
        "display_url": "https://cdn.example.com/no-date.jpg",
    }

    assert anonyig._extract_items_from_anonyig_post_node(node, "user") == []


def test_extract_items_from_post_node_can_keep_unknown_date():
    node = {
        "__typename": "GraphImage",
        "id": "unknown-date",
        "display_url": "https://cdn.example.com/no-date.jpg",
    }

    items = anonyig._extract_items_from_anonyig_post_node(node, "user", download_unknown_date=True)
    assert len(items) == 1
    assert items[0]["taken_at"] == ""


def _post_payload(*nodes: dict) -> dict:
    return {"result": {"edges": [{"node": node} for node in nodes]}}


def _dated_post(post_id: str, taken_at: datetime, *, pinned: bool = False) -> dict:
    return {
        "__typename": "GraphImage",
        "id": post_id,
        "shortcode": post_id,
        "taken_at_timestamp": int(taken_at.timestamp()),
        "is_profile_grid_pinned": pinned,
        "display_url": f"https://cdn.example.com/{post_id}.jpg",
    }


def test_posts_pagination_stop_ignores_pinned_old_post_before_recent_post():
    now = datetime.now(timezone.utc)
    payload = _post_payload(
        _dated_post("pinned-old", now - timedelta(days=20), pinned=True),
        _dated_post("recent", now),
    )

    should_stop = anonyig._should_stop_anonyig_posts_pagination(
        [payload],
        "user",
        {"lookback_days": 3, "old_non_pinned_streak_limit": 2},
    )

    assert should_stop is False


def test_posts_pagination_stop_when_non_pinned_items_are_old():
    now = datetime.now(timezone.utc)
    payload = _post_payload(_dated_post("old-a", now - timedelta(days=20)))

    should_stop = anonyig._should_stop_anonyig_posts_pagination(
        [payload],
        "user",
        {"lookback_days": 3, "old_non_pinned_streak_limit": 2},
    )

    assert should_stop is True


def test_story_payload_v2_extracts_items_from_result_items():
    payload = {
        "result": {
            "items": [
                {
                    "id": "999888",
                    "type": "video",
                    "url": "https://instagram.fdac187-1.fna.fbcdn.net/o1/v/story_v2.mp4",
                },
                {
                    "id": "999889",
                    "type": "image",
                    "url": "https://scontent.cdninstagram.com/v/story_v2.jpg",
                },
            ],
            "pageInfo": {"hasNextPage": False},
        }
    }

    items = anonyig._extract_items_from_anonyig_story_payload(payload, "bruno_perini")

    assert len(items) == 2
    assert items[0]["story_pk"] == "999888"
    assert items[0]["media_type"] == "video"
    assert items[1]["story_pk"] == "999889"
    assert items[1]["media_type"] == "image"


def test_classify_empty_payloads_accepts_v2_result_items():
    err = anonyig._classify_anonyig_empty_payloads([{"result": {"items": [], "pageInfo": {"hasNextPage": False}}}])
    assert "error=empty_unverified" in err
    assert "error_type=EmptyResult" in err


def test_posts_payload_v2_extracts_carousel_items():
    now_iso = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    payload = {
        "result": {
            "items": [
                {
                    "id": "p_v2_1",
                    "type": "carousel",
                    "takenAt": now_iso,
                    "caption": "Carrossel v2",
                    "media": [
                        {"type": "image", "url": "https://scontent.cdninstagram.com/v/c1.jpg"},
                        {"type": "video", "url": "https://scontent.cdninstagram.com/v/c2.mp4"},
                    ],
                }
            ]
        }
    }

    items = anonyig._extract_items_from_anonyig_posts_payload(payload, "bruno_perini")

    assert len(items) == 2
    assert [(i["post_id"], i["media_index"], i["media_type"]) for i in items] == [
        ("p_v2_1", 1, "image"),
        ("p_v2_1", 2, "video"),
    ]
    assert items[0]["caption"] == "Carrossel v2"
