from pathlib import Path

import pytest

from monitor_instagram.instagram_downloader import (
    load_config,
    normalize_categories,
    build_dedupe_key,
    _extract_media_fingerprint_from_url,
    _extract_story_pk_from_url,
    _dedupe_items,
    load_seen_keys,
    save_seen_keys,
)


def test_normalize_categories_accepts_defaults():
    assert normalize_categories(["stories"]) == ["stories"]


def test_normalize_categories_rejects_invalid():
    with pytest.raises(ValueError):
        normalize_categories(["invalid"])  # type: ignore[arg-type]


def test_dedupe_key_stable_for_same_url():
    url = "https://media.anonyig.com/get?__sig=abc&__expires=123&uri=xyz&filename=a.mp4"
    fp = _extract_media_fingerprint_from_url(url)
    k1 = build_dedupe_key(category="reels", username="u", media_fingerprint=fp)
    k2 = build_dedupe_key(category="reels", username="u", media_fingerprint=fp)
    assert k1 == k2


def test_seen_keys_roundtrip(tmp_path: Path):
    seen_path = tmp_path / "seen.json"
    keys = {"k1", "k2"}
    save_seen_keys(seen_path, keys)
    loaded = load_seen_keys(seen_path)
    assert loaded == keys


def test_extract_story_pk_from_ig_cache_key():
    # "MzgzNzY0NDc5NzU3NDQzMjk0Nw==" decodes to "3837644797574432947"
    url = (
        "https://scontent.cdninstagram.com/v/t51.82787-15/640176727_foo_n.jpg"
        "?ig_cache_key=MzgzNzY0NDc5NzU3NDQzMjk0Nw%3D%3D.3-ccb7-5"
    )
    assert _extract_story_pk_from_url(url) == "3837644797574432947"


def test_dedupe_items_uses_pk_across_providers():
    story_pk = "3837644797574432947"
    items = [
        {
            "provider": "anonyig",
            "download_url": "https://scontent-eze1-2.cdninstagram.com/v/t51.82787-15/640176727_18386303353155079_8329290356959789793_n.jpg?foo=bar",
            "story_pk": story_pk,
        },
        {
            "provider": "instasaved",
            "download_url": (
                "https://cdn.storynavigation.com/"
                "?aHR0cHM6Ly9zY29udGVudC1lemUxLTIuY2RuaW5zdGFncmFtLmNvbS92L3Q1MS44Mjc4Ny0xNS82NDAxNzY3MjdfMTgzODYzMDMzNTMxNTUwNzlfODMyOTI5MDM1Njk1OTc4OTc5M19uLmpwZz9pZ19jYWNoZV9rZXk9TXpnek56WTBORGM1TnpVM05EUXpNamswTnclM0QlM0QuMy1jY2I3LTU="
            ),
        },
    ]
    deduped = _dedupe_items(items)
    assert len(deduped) == 1
