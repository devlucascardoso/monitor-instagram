from monitor_instagram.reporting import build_story_item_trace


def test_build_story_item_trace_omits_download_url():
    trace = build_story_item_trace(
        {
            "provider": "AnonyIG",
            "source": "anonyig_api_stories",
            "media_type": "Video",
            "story_pk": "123",
            "media_fingerprint": "pk:123",
            "download_url": "https://example.test/private.mp4",
        },
        disposition="downloaded",
        filename="example_stories_2026-05-31.mp4",
    )

    assert trace == {
        "provider": "anonyig",
        "source": "anonyig_api_stories",
        "media_type": "video",
        "story_pk": "123",
        "media_fingerprint": "pk:123",
        "disposition": "downloaded",
        "filename": "example_stories_2026-05-31.mp4",
    }
