from monitor_instagram.story_policy import classify_story_item_acceptance


def test_accepts_trusted_story_source():
    accepted, reason = classify_story_item_acceptance(
        {"category": "stories", "source": "anonyig_api_stories"}
    )

    assert accepted is True
    assert reason == ""


def test_rejects_post_category_in_story_flow():
    accepted, reason = classify_story_item_acceptance(
        {"category": "posts", "source": "anonyig_api_posts"}
    )

    assert accepted is False
    assert reason == "ignored_non_story_category"


def test_accepts_storynavigation_story_source():
    accepted, reason = classify_story_item_acceptance(
        {"category": "stories", "source": "storynavigation_api_stories"}
    )

    assert accepted is True
    assert reason == ""


def test_accepts_sssinstagram_story_source():
    accepted, reason = classify_story_item_acceptance(
        {"category": "stories", "source": "sssinstagram_api_stories"}
    )

    assert accepted is True
    assert reason == ""


def test_rejects_untrusted_story_source():
    accepted, reason = classify_story_item_acceptance(
        {"category": "stories", "source": "anonyig_dom_fallback"}
    )

    assert accepted is False
    assert reason == "ignored_untrusted_story_source"
