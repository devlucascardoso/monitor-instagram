import base64

import monitor_instagram.extractors.common as common


def test_is_absolute_http_url_rejects_bad_values():
    assert common._is_absolute_http_url("javascript:void(0)") is False
    assert common._is_absolute_http_url("http://example.com/x") is True
    assert common._is_absolute_http_url("https://example.com/x") is True


def test_is_blocked_download_url_blocks_known_hosts():
    assert common._is_blocked_download_url("https://pinterest.com/a.jpg") is True
    assert common._is_blocked_download_url("https://cdn.example.com/a.jpg") is False


def test_is_likely_media_url_accepts_known_patterns_and_hosts():
    assert common._is_likely_media_url("https://cdn.example.com/a.jpg") is True
    assert common._is_likely_media_url("https://media.anonyig.com/get?filename=a.mp4") is True
    assert common._is_likely_media_url("javascript:void(0)") is False


def test_sanitize_username_handles_at_spaces_and_url():
    assert common._sanitize_username(" @Some User ") == "SomeUser"
    assert common._sanitize_username("instagram.com/someone/") == "someone"
    assert common._sanitize_username("https://instagram.com/a/b/c/") == "c"
    assert common._sanitize_username("../../evil") == ""
    assert common._sanitize_username("..") == ""


def test_extract_csrf_token_parses_meta_tag():
    html = '<meta name="csrf-token" content="abc123">'
    assert common._extract_csrf_token(html) == "abc123"
    assert common._extract_csrf_token("<html></html>") is None


def test_decode_b64_text_and_urlsafe_variants():
    raw = "https://cdn.example.com/a.jpg"
    enc = base64.b64encode(raw.encode("utf-8")).decode("ascii")
    assert common._decode_b64_text(enc) == raw

    enc_urlsafe = enc.replace("+", "-").replace("/", "_").rstrip("=")
    assert common._decode_urlsafe_b64(enc_urlsafe) == raw

    assert common._decode_b64_text("not b64") is None
    assert common._decode_urlsafe_b64("bm90LXVybA") is None


def test_extract_wrapped_media_url_storynavigation_and_stories_cdn():
    inner = "https://cdn.example.com/v.mp4"
    token = base64.b64encode(inner.encode("utf-8")).decode("ascii").rstrip("=")
    token = token.replace("+", "-").replace("/", "_")

    url1 = f"https://cdn.storynavigation.com/?{token}&x=1"
    assert common._extract_wrapped_media_url(url1) == inner

    url2 = f"https://stories-cdn.fun/{token}"
    assert common._extract_wrapped_media_url(url2) == inner


def test_infer_media_type_from_url_prefers_video_then_image():
    assert common._infer_media_type_from_url("https://cdn.example.com/v.mp4") == "video"
    assert common._infer_media_type_from_url("https://cdn.example.com/i.jpg") == "image"
    assert common._infer_media_type_from_url("https://example.com/noext") == ""


def test_extract_story_pk_from_url_various_sources():
    assert common._extract_story_pk_from_url("https://x.com/get?pk=123") == "123"
    assert common._extract_story_pk_from_url("https://x.com/get?id=456") == "456"

    b64 = base64.b64encode(b"3837644797574432947").decode("ascii")
    url = f"https://x.com/get?ig_cache_key={b64}.3-ccb7-5"
    assert common._extract_story_pk_from_url(url) == "3837644797574432947"


def test_extract_media_basename_and_fingerprints():
    assert common._extract_media_basename_from_url("https://x.com/a.jpeg") == "a.jpg"
    assert common._extract_media_basename_from_url("javascript:void(0)") is None

    url = "https://media.anonyig.com/get?__sig=abc&__expires=123&filename=A.JPEG"
    fp = common._extract_media_fingerprint_from_url(url)
    assert fp == "filename:a.jpg"

    url2 = "https://x.com/path/file.mp4?pk=999&__sig=zzz"
    assert common._extract_media_fingerprint_from_url(url2) == "pk:999"


def test_dedupe_items_skips_missing_url_and_dedupes_by_pk():
    items = [
        {"download_url": "", "story_pk": "1"},
        {"download_url": "https://x.com/a.jpg?pk=1"},
        {"download_url": "https://x.com/b.jpg?pk=1"},
        {"download_url": "https://x.com/c.jpg?pk=2"},
    ]
    out = common._dedupe_items(items)
    assert len(out) == 2
    assert {common._extract_story_pk_from_url(x["download_url"]) for x in out} == {"1", "2"}
