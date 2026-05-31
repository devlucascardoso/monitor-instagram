import pytest

from monitor_instagram.posts import (
    PostMediaItem,
    build_post_media_filename,
    build_post_metadata,
    build_post_metadata_filename,
    group_post_media_items_by_post,
)


def _post_item(post_id: str, media_index: int, media_type: str = "image") -> PostMediaItem:
    return {
        "provider": "anonyig",
        "category": "posts",
        "username": "alice",
        "post_id": post_id,
        "media_index": media_index,
        "taken_at": "2026-05-22T00:00:00Z",
        "instagram_url": "https://www.instagram.com/p/ABC/",
        "download_url": f"https://cdn.example.com/{post_id}-{media_index}.jpg",
        "media_type": media_type,
        "media_fingerprint": f"post:{post_id}:{media_index}",
        "caption": "caption",
        "shortcode": "ABC",
        "owner": "alice",
        "coauthors": [],
        "authors": ["alice"],
    }


def test_build_post_metadata_filename_uses_expected_shape():
    assert build_post_metadata_filename("alice", "123") == "alice_posts_123.json"


def test_build_post_metadata_filename_rejects_missing_identity():
    with pytest.raises(ValueError, match="Expected non-empty username and post_id"):
        build_post_metadata_filename("alice", "")


def test_build_post_media_filename_uses_expected_shape():
    assert build_post_media_filename("alice", "123", 2, "jpg") == "alice_posts_123_2.jpg"


def test_build_post_media_filename_rejects_invalid_index():
    with pytest.raises(ValueError, match="Expected integer >= 1"):
        build_post_media_filename("alice", "123", 0, ".jpg")


def test_build_post_media_filename_rejects_missing_identity():
    with pytest.raises(ValueError, match="Expected non-empty username and post_id"):
        build_post_media_filename("", "123", 1, ".jpg")


def test_group_post_media_items_by_post_preserves_items():
    first = _post_item("123", 1)
    second = _post_item("123", 2, "video")

    assert group_post_media_items_by_post([first, second]) == {"123": [first, second]}


def test_build_post_metadata_orders_media_entries():
    second = _post_item("123", 2, "video")
    first = _post_item("123", 1)

    metadata = build_post_metadata([second, first], {1: ("one.jpg", "downloaded"), 2: ("two.mp4", "failed")})

    assert metadata["post_id"] == "123"
    assert metadata["owner"] == "alice"
    assert metadata["coauthors"] == []
    assert metadata["authors"] == ["alice"]
    assert metadata["media"] == [
        {"media_index": 1, "filename": "one.jpg", "media_type": "image", "status": "downloaded"},
        {"media_index": 2, "filename": "two.mp4", "media_type": "video", "status": "failed"},
    ]


def test_build_post_metadata_preserves_collaboration_authors():
    item = _post_item("123", 1)
    item["owner"] = "owner_profile"
    item["coauthors"] = ["coauthor_a", "alice"]
    item["authors"] = ["owner_profile", "coauthor_a", "alice"]

    metadata = build_post_metadata([item], {1: ("one.jpg", "downloaded")})

    assert metadata["owner"] == "owner_profile"
    assert metadata["coauthors"] == ["coauthor_a", "alice"]
    assert metadata["authors"] == ["owner_profile", "coauthor_a", "alice"]


def test_build_post_metadata_rejects_invalid_status():
    item = _post_item("123", 1)

    with pytest.raises(ValueError, match="Expected one of"):
        build_post_metadata([item], {1: ("one.jpg", "pending")})
