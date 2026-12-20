from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Tuple

from ..config_runtime import MISSION_CATEGORY
from ..posts import POSTS_CATEGORY, PostMediaItem
from .common import (
    _dedupe_items,
    _extract_media_fingerprint_from_url,
    _infer_media_type_from_url,
    _is_likely_media_url,
    _sanitize_username,
)
from .diagnostics import format_provider_exception, format_provider_failure

try:
    from playwright.sync_api import sync_playwright
except Exception:
    sync_playwright = None

SSSINSTAGRAM_URL = "https://sssinstagram.com/story-saver"
SSSINSTAGRAM_API_HOST = "api-wh.sssinstagram.com"
SSSINSTAGRAM_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)


def _pick_sssinstagram_url(item: dict) -> str:
    for key in ("url", "urlDownloadable", "urlWrapped", "thumbnailUrl", "thumbnailUrlDownloadable"):
        candidate = item.get(key)
        if isinstance(candidate, str) and candidate.strip() and _is_likely_media_url(candidate.strip()):
            return candidate.strip()
    return ""


def _parse_sssinstagram_taken_at(raw: object) -> Optional[datetime]:
    if isinstance(raw, bool) or raw in (None, ""):
        return None
    if isinstance(raw, (int, float)):
        return datetime.fromtimestamp(raw, tz=timezone.utc)
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _is_within_lookback(taken_at: Optional[datetime], posts_config: dict, now_utc: datetime) -> bool:
    if taken_at is None:
        return bool(posts_config.get("download_unknown_date", False))
    lookback_days = int(posts_config.get("lookback_days", 3))
    return taken_at >= now_utc - timedelta(days=lookback_days)


def _build_sssinstagram_story_item(raw: object, username: str) -> Optional[dict]:
    if not isinstance(raw, dict):
        return None
    media_url = _pick_sssinstagram_url(raw)
    if not media_url:
        return None
    raw_type = str(raw.get("type") or "").strip().lower()
    media_type = raw_type if raw_type in {"image", "video"} else _infer_media_type_from_url(media_url)
    story_pk = str(raw.get("id") or "").strip()
    fingerprint = f"pk:{story_pk}" if story_pk else _extract_media_fingerprint_from_url(media_url)
    return {
        "provider": "sssinstagram",
        "category": MISSION_CATEGORY,
        "source": "sssinstagram_api_stories",
        "username": username,
        "instagram_url": "",
        "download_url": media_url,
        "media_type": media_type,
        "story_pk": story_pk,
        "media_fingerprint": fingerprint,
    }


def _parse_sssinstagram_stories(payload: object, username: str) -> Tuple[List[dict], Optional[str]]:
    clean_username = _sanitize_username(username)
    if not isinstance(payload, dict) or not isinstance(payload.get("result"), dict):
        return [], format_provider_failure(
            "sssinstagram", "stories_payload", "InvalidPayload", "provider_error", "expected result object"
        )
    raw_items = payload["result"].get("items")
    if raw_items is None:
        return [], None
    if not isinstance(raw_items, list):
        return [], format_provider_failure(
            "sssinstagram", "stories_payload", "InvalidPayload", "provider_error", "expected items list"
        )
    out = [item for raw in raw_items if (item := _build_sssinstagram_story_item(raw, clean_username)) is not None]
    return _dedupe_items(out), None


def _extract_sssinstagram_usernames(values: object) -> List[str]:
    if not isinstance(values, list):
        return []
    out: List[str] = []
    for entry in values:
        name = entry.get("username") if isinstance(entry, dict) else entry
        if isinstance(name, str) and name.strip() and name.strip() not in out:
            out.append(name.strip())
    return out


def _expand_sssinstagram_post(node: dict, username: str, taken_at_iso: str) -> List[PostMediaItem]:
    post_id = str(node.get("id") or "").strip()
    if not post_id:
        return []
    media_list = node.get("media")
    if not isinstance(media_list, list) or not media_list:
        media_list = [node]
    owner_obj = node.get("owner") if isinstance(node.get("owner"), dict) else {}
    owner = str(owner_obj.get("username") or "").strip()
    coauthors = _extract_sssinstagram_usernames(node.get("coauthors"))
    shortcode = str(node.get("shortcode") or "").strip()
    permalink = str(node.get("permalink") or "").strip()
    caption = str(node.get("caption") or "").strip()
    out: List[PostMediaItem] = []
    for idx, media in enumerate(media_list, start=1):
        if not isinstance(media, dict):
            continue
        url = _pick_sssinstagram_url(media)
        if not url:
            continue
        raw_type = str(media.get("type") or "").strip().lower()
        media_type = raw_type if raw_type in {"image", "video"} else _infer_media_type_from_url(url)
        item: PostMediaItem = {
            "provider": "sssinstagram",
            "category": POSTS_CATEGORY,
            "username": username,
            "post_id": post_id,
            "media_index": idx,
            "taken_at": taken_at_iso,
            "instagram_url": permalink,
            "download_url": url,
            "media_type": media_type,
            "media_fingerprint": f"post:{post_id}:{idx}",
            "caption": caption,
            "shortcode": shortcode,
        }
        if owner:
            item["owner"] = owner
        if coauthors:
            item["coauthors"] = coauthors
        out.append(item)
    return out


def _parse_sssinstagram_posts(
    payload: object,
    username: str,
    posts_config: dict,
    reference_now: Optional[datetime] = None,
) -> Tuple[List[PostMediaItem], Optional[str]]:
    if not isinstance(payload, dict) or not isinstance(payload.get("result"), dict):
        return [], format_provider_failure(
            "sssinstagram", "posts_payload", "InvalidPayload", "provider_error", "expected result object"
        )
    raw_items = payload["result"].get("items")
    if not isinstance(raw_items, list):
        return [], format_provider_failure(
            "sssinstagram", "posts_payload", "InvalidPayload", "provider_error", "expected items list"
        )
    now_utc = reference_now or datetime.now(timezone.utc)
    max_items = max(1, int(posts_config.get("max_items_per_profile", 30)))
    clean_username = _sanitize_username(username)
    out: List[PostMediaItem] = []
    for node in raw_items:
        if not isinstance(node, dict):
            continue
        taken_at = _parse_sssinstagram_taken_at(node.get("takenAt"))
        if not _is_within_lookback(taken_at, posts_config, now_utc):
            continue
        taken_at_iso = taken_at.isoformat().replace("+00:00", "Z") if taken_at else ""
        out.extend(_expand_sssinstagram_post(node, clean_username, taken_at_iso))
        if len(out) >= max_items:
            return out[:max_items], None
    return out, None


def _click_stories_tab(page: object, timeout_ms: int) -> None:
    btn = page.locator("button").filter(has_text="STORIES").first
    btn.wait_for(state="visible", timeout=min(15000, max(5000, timeout_ms)))
    btn.click(timeout=5000)
    page.wait_for_timeout(6000)


def _capture_sssinstagram_payloads(
    *, username: str, headless: bool, timeout_ms: int, click_stories: bool
) -> Tuple[Dict[str, object], Optional[str]]:
    if sync_playwright is None:
        return {}, format_provider_failure(
            "sssinstagram", "dependency", "PlaywrightMissing", "provider_error", "playwright not installed"
        )
    captured: Dict[str, object] = {}
    stage = "browser_launch"
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=headless)
            context = browser.new_context(user_agent=SSSINSTAGRAM_UA)
            page = context.new_page()

            def _on_response(resp: object) -> None:
                if SSSINSTAGRAM_API_HOST not in resp.url:
                    return
                key = resp.url.rsplit("/", 1)[-1].split("?", 1)[0]
                if resp.status == 200:
                    try:
                        captured[key] = resp.json()
                    except Exception:
                        pass

            page.on("response", _on_response)
            stage = "navigate"
            page.goto(SSSINSTAGRAM_URL, timeout=timeout_ms, wait_until="domcontentloaded")
            page.wait_for_timeout(2000)
            stage = "search"
            inp = page.locator('input[type="text"], input[type="search"], input[type="url"], input:not([type])').first
            inp.fill(username, timeout=min(10000, timeout_ms))
            page.keyboard.press("Enter")
            page.wait_for_timeout(7000)
            if click_stories and "stories" not in captured:
                stage = "stories_tab"
                _click_stories_tab(page, timeout_ms)
            browser.close()
        return captured, None
    except Exception as exc:
        return captured, format_provider_exception("sssinstagram", stage, exc)


def _check_sssinstagram_user_info(captured: Dict[str, object], username: str) -> Optional[str]:
    user_info = captured.get("userInfo")
    if not isinstance(user_info, dict):
        return None
    result = user_info.get("result")
    if result is None:
        return format_provider_failure(
            "sssinstagram", "profile_lookup", "ProfileNotFound", "not_found", f"profile @{username} not found"
        )
    if isinstance(result, dict) and result.get("isPrivate"):
        return format_provider_failure(
            "sssinstagram", "profile_lookup", "PrivateProfile", "private", f"profile @{username} is private"
        )
    return None


def extract_items_sssinstagram_stories_playwright(
    *, username: str, headless: bool, timeout_ms: int
) -> Tuple[List[dict], Optional[str]]:
    """Extract active stories for a public profile using sssinstagram.com.

    Example: items, err = extract_items_sssinstagram_stories_playwright(username="alice", headless=True, timeout_ms=30000)
    """
    clean_username = _sanitize_username(username)
    if not clean_username:
        return [], "username invalido"
    captured, err = _capture_sssinstagram_payloads(
        username=clean_username, headless=headless, timeout_ms=timeout_ms, click_stories=True
    )
    if err and "stories" not in captured:
        return [], err
    profile_err = _check_sssinstagram_user_info(captured, clean_username)
    if profile_err:
        return [], profile_err
    if "stories" not in captured:
        return [], format_provider_failure(
            "sssinstagram", "api_capture", "MissingApiResponse", "empty_unverified", "stories response not captured"
        )
    return _parse_sssinstagram_stories(captured["stories"], clean_username)


def extract_items_sssinstagram_posts_playwright(
    *,
    username: str,
    posts_config: dict,
    headless: bool,
    timeout_ms: int,
    reference_now: Optional[datetime] = None,
) -> Tuple[List[PostMediaItem], Optional[str]]:
    """Extract recent posts for a public profile using sssinstagram.com.

    Example: items, err = extract_items_sssinstagram_posts_playwright(username="alice", posts_config={"lookback_days": 3}, headless=True, timeout_ms=30000)
    """
    clean_username = _sanitize_username(username)
    if not clean_username:
        return [], "username invalido"
    captured, err = _capture_sssinstagram_payloads(
        username=clean_username, headless=headless, timeout_ms=timeout_ms, click_stories=False
    )
    if err and "posts" not in captured:
        return [], err
    profile_err = _check_sssinstagram_user_info(captured, clean_username)
    if profile_err:
        return [], profile_err
    if "posts" not in captured:
        return [], format_provider_failure(
            "sssinstagram", "api_capture", "MissingApiResponse", "empty_unverified", "posts response not captured"
        )
    return _parse_sssinstagram_posts(captured["posts"], clean_username, posts_config, reference_now=reference_now)
