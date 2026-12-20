import base64
import time
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Tuple

import requests

from ..config_runtime import MISSION_CATEGORY
from ..posts import POSTS_CATEGORY, PostMediaItem
from ..reporting import LOGGER
from .common import (
    _dedupe_items,
    _extract_csrf_token,
    _extract_media_fingerprint_from_url,
    _infer_media_type_from_url,
    _is_likely_media_url,
    _sanitize_username,
)
from .diagnostics import format_provider_exception, format_provider_failure

STORYNAVIGATION_BASE_URL = "https://storynavigation.com"
STORYNAVIGATION_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)


def _decode_storynavigation_url(raw: object) -> str:
    if not isinstance(raw, str) or not raw.strip():
        return ""
    candidate = raw.strip()
    if candidate.startswith(("http://", "https://")):
        return candidate if _is_likely_media_url(candidate) else ""
    try:
        padded = candidate + ("=" * (-len(candidate) % 4))
        decoded = base64.b64decode(padded).decode("utf-8", errors="replace").strip()
    except Exception:
        return ""
    return decoded if _is_likely_media_url(decoded) else ""


def _build_storynavigation_headers(landing_url: str, csrf_token: str) -> Dict[str, str]:
    return {
        "User-Agent": STORYNAVIGATION_UA,
        "Referer": landing_url,
        "Origin": STORYNAVIGATION_BASE_URL,
        "Content-Type": "application/json",
        "X-Requested-With": "XMLHttpRequest",
        "X-CSRF-TOKEN": csrf_token,
        "Accept": "application/json, text/plain, */*",
    }


def _create_storynavigation_session(
    username: str, timeout_s: int, session: Optional[requests.Session] = None
) -> Tuple[Optional[requests.Session], Dict[str, str], Optional[str]]:
    active = session or requests.Session()
    landing_url = f"{STORYNAVIGATION_BASE_URL}/user/{username}"
    response = active.get(landing_url, headers={"User-Agent": STORYNAVIGATION_UA}, timeout=timeout_s)
    if response.status_code != 200:
        error = format_provider_failure(
            "storynavigation", "landing_response", "HttpStatus", "provider_error", f"status={response.status_code}"
        )
        return None, {}, error
    csrf = _extract_csrf_token(response.text)
    if not csrf:
        error = format_provider_failure(
            "storynavigation", "landing_parse", "MissingCsrf", "blocked", "csrf token absent"
        )
        return None, {}, error
    return active, _build_storynavigation_headers(landing_url, csrf), None


def _fetch_storynavigation_profile(
    session: requests.Session, headers: Dict[str, str], username: str, timeout_s: int
) -> Tuple[Optional[dict], Optional[str]]:
    url = f"{STORYNAVIGATION_BASE_URL}/get-user-profile"
    response = session.post(url, headers=headers, json={"user_name": username}, timeout=timeout_s)
    if response.status_code != 200:
        error = format_provider_failure(
            "storynavigation", "profile_response", "HttpStatus", "provider_error", f"status={response.status_code}"
        )
        return None, error
    payload = response.json()
    if not isinstance(payload, dict):
        return None, format_provider_failure(
            "storynavigation", "profile_payload", "InvalidPayload", "provider_error", "expected dict profile payload"
        )
    if not payload.get("found"):
        return None, format_provider_failure(
            "storynavigation", "profile_lookup", "ProfileNotFound", "not_found", f"profile @{username} not found"
        )
    if payload.get("isPrivate"):
        return None, format_provider_failure(
            "storynavigation", "profile_lookup", "PrivateProfile", "private", f"profile @{username} is private"
        )
    return payload, None


def _extract_storynavigation_story_pk(raw_id: object) -> str:
    text = str(raw_id or "").strip()
    return text.split("_", 1)[0].strip() if text else ""


def _pick_storynavigation_story_media(story: dict) -> Tuple[str, str]:
    raw_type = str(story.get("type") or "").strip().lower()
    video_url = _decode_storynavigation_url(story.get("videoUrl"))
    if video_url:
        return video_url, "video"
    for key in ("url", "thumbnailUrl"):
        decoded = _decode_storynavigation_url(story.get(key))
        if decoded:
            media_type = raw_type if raw_type in {"image", "video"} else _infer_media_type_from_url(decoded)
            return decoded, media_type
    return "", ""


def _parse_storynavigation_stories(payload: object, username: str) -> Tuple[List[dict], Optional[str]]:
    clean_username = _sanitize_username(username)
    if not isinstance(payload, dict):
        return [], format_provider_failure(
            "storynavigation", "stories_payload", "InvalidPayload", "provider_error", "expected dict stories payload"
        )
    raw_stories = payload.get("lastStories")
    if raw_stories is False or raw_stories == []:
        return [], None
    if not isinstance(raw_stories, list):
        return [], format_provider_failure(
            "storynavigation", "stories_payload", "InvalidPayload", "provider_error", "expected lastStories list or false"
        )
    items: List[dict] = []
    for story in raw_stories:
        item = _build_story_item_from_storynavigation(story, clean_username)
        if item:
            items.append(item)
    return _dedupe_items(items), None


def _build_story_item_from_storynavigation(story: object, username: str) -> Optional[dict]:
    if not isinstance(story, dict):
        return None
    media_url, media_type = _pick_storynavigation_story_media(story)
    if not media_url:
        return None
    story_pk = _extract_storynavigation_story_pk(story.get("id"))
    fingerprint = f"pk:{story_pk}" if story_pk else _extract_media_fingerprint_from_url(media_url)
    return {
        "provider": "storynavigation",
        "category": MISSION_CATEGORY,
        "source": "storynavigation_api_stories",
        "username": username,
        "instagram_url": "",
        "download_url": media_url,
        "media_type": media_type,
        "story_pk": story_pk,
        "media_fingerprint": fingerprint,
    }


def _parse_storynavigation_datetime(raw: object) -> Optional[datetime]:
    if not isinstance(raw, str) or not raw.strip():
        return None
    text = raw.strip()
    for fmt in ("%d %B %Y %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%SZ"):
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def _is_post_within_lookback(taken_at: Optional[datetime], posts_config: dict, now_utc: datetime) -> bool:
    if taken_at is None:
        return bool(posts_config.get("download_unknown_date", False))
    lookback_days = int(posts_config.get("lookback_days", 3))
    cutoff = now_utc - timedelta(days=lookback_days)
    return taken_at >= cutoff


def _build_post_media_item(
    *,
    username: str,
    post_id: str,
    media_index: int,
    taken_at_iso: str,
    download_url: str,
    media_type: str,
    caption: str,
) -> PostMediaItem:
    return {
        "provider": "storynavigation",
        "category": POSTS_CATEGORY,
        "username": username,
        "post_id": post_id,
        "media_index": media_index,
        "taken_at": taken_at_iso,
        "instagram_url": "",
        "download_url": download_url,
        "media_type": media_type,
        "media_fingerprint": f"post:{post_id}:{media_index}",
        "caption": caption,
        "shortcode": "",
    }


def _expand_storynavigation_post_node(node: dict, username: str, taken_at_iso: str) -> List[PostMediaItem]:
    post_id = str(node.get("id") or "").strip()
    if not post_id:
        return []
    caption = str(node.get("caption") or "").strip()
    sidecar = node.get("sidecarItems")
    if isinstance(sidecar, list) and sidecar:
        return _expand_storynavigation_sidecar(sidecar, username, post_id, taken_at_iso, caption)
    video_url = _decode_storynavigation_url(node.get("videoUrl"))
    if video_url:
        return [_build_post_media_item(
            username=username, post_id=post_id, media_index=1,
            taken_at_iso=taken_at_iso, download_url=video_url, media_type="video", caption=caption,
        )]
    image_url = _decode_storynavigation_url(node.get("thumbnailUrl") or node.get("display_url"))
    if not image_url:
        return []
    media_type = "video" if bool(node.get("isVideo")) else "image"
    return [_build_post_media_item(
        username=username, post_id=post_id, media_index=1,
        taken_at_iso=taken_at_iso, download_url=image_url, media_type=media_type, caption=caption,
    )]


def _expand_storynavigation_sidecar(
    sidecar: list, username: str, post_id: str, taken_at_iso: str, caption: str
) -> List[PostMediaItem]:
    out: List[PostMediaItem] = []
    for idx, child in enumerate(sidecar, start=1):
        if not isinstance(child, dict):
            continue
        video_url = _decode_storynavigation_url(child.get("video_url") or child.get("videoUrl"))
        image_url = _decode_storynavigation_url(child.get("display_url") or child.get("thumbnailUrl"))
        url = video_url or image_url
        if not url:
            continue
        media_type = "video" if (video_url or bool(child.get("is_video"))) else "image"
        out.append(_build_post_media_item(
            username=username, post_id=post_id, media_index=idx,
            taken_at_iso=taken_at_iso, download_url=url, media_type=media_type, caption=caption,
        ))
    return out


def _parse_storynavigation_posts(
    payload: object,
    username: str,
    posts_config: dict,
    reference_now: Optional[datetime] = None,
) -> Tuple[List[PostMediaItem], Optional[str]]:
    if not isinstance(payload, list):
        return [], format_provider_failure(
            "storynavigation", "posts_payload", "InvalidPayload", "provider_error", "expected list posts payload"
        )
    now_utc = reference_now or datetime.now(timezone.utc)
    max_items = max(1, int(posts_config.get("max_items_per_profile", 30)))
    clean_username = _sanitize_username(username)
    items: List[PostMediaItem] = []
    for node in payload:
        if not isinstance(node, dict):
            continue
        taken_at = _parse_storynavigation_datetime(node.get("createdTime"))
        if not _is_post_within_lookback(taken_at, posts_config, now_utc):
            continue
        taken_at_iso = taken_at.isoformat().replace("+00:00", "Z") if taken_at else ""
        items.extend(_expand_storynavigation_post_node(node, clean_username, taken_at_iso))
        if len(items) >= max_items:
            return items[:max_items], None
    return items, None


def _run_storynavigation_stories_attempt(
    username: str, timeout_s: int, session: Optional[requests.Session]
) -> Tuple[List[dict], Optional[str]]:
    active, headers, err = _create_storynavigation_session(username, timeout_s, session=session)
    if err or active is None:
        return [], err
    profile, err = _fetch_storynavigation_profile(active, headers, username, timeout_s)
    if err or profile is None:
        return [], err
    account_info = profile.get("accountInfo") if isinstance(profile.get("accountInfo"), dict) else {}
    uid = account_info.get("id")
    body = {"userName": username, "isPrivate": bool(profile.get("isPrivate", False)), "instagramUserId": uid}
    response = active.post(f"{STORYNAVIGATION_BASE_URL}/get-user-last-stories", headers=headers, json=body, timeout=timeout_s)
    if response.status_code != 200:
        return [], format_provider_failure(
            "storynavigation", "stories_response", "HttpStatus", "provider_error", f"status={response.status_code}"
        )
    return _parse_storynavigation_stories(response.json(), username)


def _run_storynavigation_posts_attempt(
    username: str,
    posts_config: dict,
    timeout_s: int,
    reference_now: Optional[datetime],
    session: Optional[requests.Session],
) -> Tuple[List[PostMediaItem], Optional[str]]:
    active, headers, err = _create_storynavigation_session(username, timeout_s, session=session)
    if err or active is None:
        return [], err
    url = f"{STORYNAVIGATION_BASE_URL}/get-user-medias"
    response = active.post(url, headers=headers, json={"user_name": username}, timeout=timeout_s)
    if response.status_code != 200:
        return [], format_provider_failure(
            "storynavigation", "posts_response", "HttpStatus", "provider_error", f"status={response.status_code}"
        )
    return _parse_storynavigation_posts(response.json(), username, posts_config, reference_now=reference_now)


def extract_items_storynavigation_stories_api(
    *,
    username: str,
    timeout_s: int,
    retries: int,
    session: Optional[requests.Session] = None,
) -> Tuple[List[dict], Optional[str]]:
    """Extract active stories for a public profile using storynavigation.com.

    Example: items, err = extract_items_storynavigation_stories_api(username="alice", timeout_s=20, retries=2)
    """
    clean_username = _sanitize_username(username)
    if not clean_username:
        return [], "username invalido"
    last_error: Optional[str] = None
    attempts = max(1, retries)
    for attempt in range(1, attempts + 1):
        try:
            return _run_storynavigation_stories_attempt(clean_username, timeout_s, session=session)
        except Exception as exc:
            last_error = format_provider_exception("storynavigation", "stories_request", exc)
        if attempt < attempts:
            LOGGER.warning("StoryNavigation tentativa %s/%s falhou para @%s: %s", attempt, attempts, clean_username, last_error)
            time.sleep(min(5, 2 ** (attempt - 1)))
    return [], last_error


def extract_items_storynavigation_posts_api(
    *,
    username: str,
    posts_config: dict,
    timeout_s: int,
    retries: int,
    reference_now: Optional[datetime] = None,
    session: Optional[requests.Session] = None,
) -> Tuple[List[PostMediaItem], Optional[str]]:
    """Extract recent posts for a public profile using storynavigation.com.

    Example: items, err = extract_items_storynavigation_posts_api(username="alice", posts_config={"lookback_days": 3}, timeout_s=20, retries=2)
    """
    clean_username = _sanitize_username(username)
    if not clean_username:
        return [], "username invalido"
    last_error: Optional[str] = None
    attempts = max(1, retries)
    for attempt in range(1, attempts + 1):
        try:
            return _run_storynavigation_posts_attempt(clean_username, posts_config, timeout_s, reference_now, session)
        except Exception as exc:
            last_error = format_provider_exception("storynavigation", "posts_request", exc)
        if attempt < attempts:
            LOGGER.warning("StoryNavigation posts tentativa %s/%s falhou para @%s: %s", attempt, attempts, clean_username, last_error)
            time.sleep(min(5, 2 ** (attempt - 1)))
    return [], last_error
