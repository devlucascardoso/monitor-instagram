import base64
from datetime import datetime, timezone

import requests

from monitor_instagram.config_runtime import normalize_provider_preference
from monitor_instagram.extractors.storynavigation import (
    extract_items_storynavigation_posts_api,
    extract_items_storynavigation_stories_api,
)


def _b64(value: str) -> str:
    return base64.b64encode(value.encode("utf-8")).decode("ascii")


class FakeHttpResponse:
    def __init__(self, status_code: int = 200, text: str = "", json_data: object = None):
        self.status_code = status_code
        self.text = text
        self._json_data = json_data

    def json(self) -> object:
        return self._json_data


class FakeStoryNavigationSession:
    def __init__(self, get_response: FakeHttpResponse, post_responses: dict[str, FakeHttpResponse | Exception]):
        self.get_response = get_response
        self.post_responses = post_responses
        self.post_calls: list[tuple[str, dict]] = []

    def get(self, url: str, headers: dict, timeout: int) -> FakeHttpResponse:
        return self.get_response

    def post(self, url: str, headers: dict, json: dict, timeout: int) -> FakeHttpResponse:
        self.post_calls.append((url, json))
        for suffix, response in self.post_responses.items():
            if url.endswith(suffix):
                if isinstance(response, Exception):
                    raise response
                return response
        raise AssertionError(f"Unexpected POST url={url}")


def _landing_ok() -> FakeHttpResponse:
    return FakeHttpResponse(200, text='<meta name="csrf-token" content="csrf123">')


def test_stories_extracts_video_and_image_with_b64_urls() -> None:
    video_url = "https://scontent.cdninstagram.com/v/story_1.mp4"
    image_url = "https://scontent.cdninstagram.com/v/story_2.jpg"
    session = FakeStoryNavigationSession(
        get_response=_landing_ok(),
        post_responses={
            "/get-user-profile": FakeHttpResponse(200, json_data={"found": True, "isPrivate": False, "accountInfo": {"id": 42}}),
            "/get-user-last-stories": FakeHttpResponse(
                200,
                json_data={
                    "lastStories": [
                        {"id": "111_42", "type": "video", "videoUrl": _b64(video_url), "thumbnailUrl": _b64(image_url)},
                        {"id": "222_42", "type": "image", "thumbnailUrl": _b64(image_url)},
                    ]
                },
            ),
        },
    )

    items, error = extract_items_storynavigation_stories_api(
        username="alice", timeout_s=10, retries=1, session=session
    )

    assert error is None
    assert len(items) == 2
    assert items[0]["provider"] == "storynavigation"
    assert items[0]["download_url"] == video_url
    assert items[0]["media_type"] == "video"
    assert items[0]["story_pk"] == "111"
    assert items[1]["download_url"] == image_url
    assert items[1]["media_type"] == "image"
    assert session.post_calls[1][1] == {"userName": "alice", "isPrivate": False, "instagramUserId": 42}


def test_stories_handles_no_stories_false() -> None:
    session = FakeStoryNavigationSession(
        get_response=_landing_ok(),
        post_responses={
            "/get-user-profile": FakeHttpResponse(200, json_data={"found": True, "isPrivate": False, "accountInfo": {"id": 42}}),
            "/get-user-last-stories": FakeHttpResponse(200, json_data={"lastStories": False}),
        },
    )

    items, error = extract_items_storynavigation_stories_api(
        username="alice", timeout_s=10, retries=1, session=session
    )

    assert items == []
    assert error is None


def test_stories_classifies_not_found_and_private_profiles() -> None:
    not_found_session = FakeStoryNavigationSession(
        get_response=_landing_ok(),
        post_responses={"/get-user-profile": FakeHttpResponse(200, json_data={"found": False})},
    )
    items_nf, err_nf = extract_items_storynavigation_stories_api(
        username="missing", timeout_s=10, retries=1, session=not_found_session
    )
    assert items_nf == []
    assert err_nf is not None and "error=not_found" in err_nf

    private_session = FakeStoryNavigationSession(
        get_response=_landing_ok(),
        post_responses={"/get-user-profile": FakeHttpResponse(200, json_data={"found": True, "isPrivate": True})},
    )
    items_pr, err_pr = extract_items_storynavigation_stories_api(
        username="secret", timeout_s=10, retries=1, session=private_session
    )
    assert items_pr == []
    assert err_pr is not None and "error=private" in err_pr


def test_stories_reports_timeout_exception() -> None:
    session = FakeStoryNavigationSession(
        get_response=_landing_ok(),
        post_responses={"/get-user-profile": requests.ReadTimeout("timed out")},
    )

    items, error = extract_items_storynavigation_stories_api(
        username="alice", timeout_s=5, retries=1, session=session
    )

    assert items == []
    assert error is not None
    assert "provider=storynavigation" in error
    assert "ReadTimeout" in error


def test_posts_expands_sidecar_video_image_and_skips_old_pinned() -> None:
    img1 = "https://scontent.cdninstagram.com/v/p1.jpg"
    img2 = "https://scontent.cdninstagram.com/v/p2.jpg"
    vid1 = "https://scontent.cdninstagram.com/v/p3.mp4"
    now = datetime(2026, 12, 20, 12, 0, 0, tzinfo=timezone.utc)
    payload = [
        {"id": "old_pinned", "type": "image", "isVideo": False, "createdTime": "01 September 2026 10:00:00", "thumbnailUrl": _b64(img1)},
        {
            "id": "recent_sidecar",
            "type": "sidecar",
            "isVideo": False,
            "caption": "Carrossel",
            "createdTime": "19 December 2026 14:44:36",
            "sidecarItems": [
                {"display_url": _b64(img1), "is_video": False},
                {"display_url": _b64(img2), "video_url": _b64(vid1), "is_video": True},
            ],
        },
        {"id": "recent_image", "type": "image", "isVideo": False, "caption": "Foto", "createdTime": "18 December 2026 12:00:00", "thumbnailUrl": _b64(img2)},
        {"id": "unknown_date", "type": "image", "isVideo": False, "createdTime": "", "thumbnailUrl": _b64(img1)},
    ]
    session = FakeStoryNavigationSession(
        get_response=_landing_ok(),
        post_responses={"/get-user-medias": FakeHttpResponse(200, json_data=payload)},
    )

    items, error = extract_items_storynavigation_posts_api(
        username="alice",
        posts_config={"lookback_days": 3, "download_unknown_date": False, "max_items_per_profile": 30},
        timeout_s=10,
        retries=1,
        reference_now=now,
        session=session,
    )

    assert error is None
    assert len(items) == 3
    assert [(item["post_id"], item["media_index"], item["media_type"]) for item in items] == [
        ("recent_sidecar", 1, "image"),
        ("recent_sidecar", 2, "video"),
        ("recent_image", 1, "image"),
    ]
    assert items[0]["download_url"] == img1
    assert items[1]["download_url"] == vid1
    assert items[0]["taken_at"] == "2026-12-19T14:44:36Z"


def test_normalize_provider_preference_keeps_explicit_storynavigation() -> None:
    assert normalize_provider_preference(["storynavigation"]) == ["storynavigation"]
    assert normalize_provider_preference([]) == ["anonyig", "instasaved"]
