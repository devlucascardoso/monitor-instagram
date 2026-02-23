from typing import List, Optional
from urllib.parse import urljoin

from config_runtime import MISSION_CATEGORY
from extractors.common import (
    _dedupe_items,
    _extract_media_fingerprint_from_url,
    _infer_media_type_from_url,
    _is_likely_media_url,
    _sanitize_username,
)

try:
    from playwright.sync_api import sync_playwright
except Exception:
    sync_playwright = None


def _extract_items_from_anonyig_story_payload(payload: dict, username: str) -> List[dict]:
    result = payload.get("result") if isinstance(payload, dict) else None
    if not isinstance(result, list):
        return []

    out: List[dict] = []
    clean_username = _sanitize_username(username)

    for story in result:
        if not isinstance(story, dict):
            continue

        media_url: Optional[str] = None
        media_type = ""
        story_pk = str(story.get("pk") or story.get("id") or "").strip()

        video_versions = story.get("video_versions")
        if isinstance(video_versions, list) and video_versions:
            first_video = video_versions[0] if isinstance(video_versions[0], dict) else None
            if isinstance(first_video, dict):
                candidate = first_video.get("url")
                if isinstance(candidate, str) and candidate:
                    media_url = candidate
                    media_type = "video"

        if not media_url:
            image_versions = story.get("image_versions2")
            candidates = image_versions.get("candidates") if isinstance(image_versions, dict) else None
            if isinstance(candidates, list) and candidates:
                first_image = candidates[0] if isinstance(candidates[0], dict) else None
                if isinstance(first_image, dict):
                    candidate = first_image.get("url")
                    if isinstance(candidate, str) and candidate:
                        media_url = candidate
                        media_type = "image"

        if not media_url:
            continue
        if not _is_likely_media_url(media_url):
            continue

        out.append(
            {
                "provider": "anonyig",
                "category": MISSION_CATEGORY,
                "username": clean_username,
                "instagram_url": "",
                "download_url": media_url,
                "media_type": media_type,
                "story_pk": story_pk,
                "media_fingerprint": (f"pk:{story_pk}" if story_pk else _extract_media_fingerprint_from_url(media_url)),
            }
        )

    return _dedupe_items(out)


def extract_items_anonyig_playwright(*, username: str, category: str, headless: bool, timeout_ms: int) -> List[dict]:
    if category != MISSION_CATEGORY:
        return []
    if sync_playwright is None:
        raise RuntimeError("Playwright nao esta instalado. Instale playwright e rode a instalacao do browser.")

    clean_username = _sanitize_username(username)
    if not clean_username:
        return []

    payloads: List[dict] = []

    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=headless)
            page = browser.new_page()

            def on_response(response):
                if "/api/v1/instagram/stories" not in response.url:
                    return
                if response.request.resource_type not in {"xhr", "fetch"}:
                    return
                if response.status != 200:
                    return
                try:
                    body = response.json()
                except Exception:
                    return
                if isinstance(body, dict):
                    payloads.append(body)

            page.on("response", on_response)

            try:
                page.goto("https://anonyig.com/en1/", timeout=timeout_ms)
                page.wait_for_load_state("domcontentloaded", timeout=timeout_ms)
                page.wait_for_timeout(1200)

                search = page.locator("input").first
                search.fill(clean_username)
                search.press("Enter")

                page.wait_for_load_state("domcontentloaded", timeout=timeout_ms)
                page.wait_for_timeout(3500)

                clicked = False
                stories_btn = page.locator("button.tabs-component__button:has-text('stories')")
                if stories_btn.count() > 0:
                    try:
                        stories_btn.first.click(timeout=3000, force=True)
                        clicked = True
                    except Exception:
                        clicked = False

                if not clicked:
                    clicked = bool(
                        page.evaluate(
                            """() => {
                                const btns = Array.from(document.querySelectorAll('button.tabs-component__button'));
                                const stories = btns.find(b => (b.textContent || '').trim().toLowerCase() === 'stories');
                                if (!stories) return false;
                                stories.click();
                                return true;
                            }"""
                        )
                    )

                page.wait_for_timeout(4500)

                api_items: List[dict] = []
                for payload in payloads:
                    api_items.extend(_extract_items_from_anonyig_story_payload(payload, clean_username))

                if api_items:
                    return _dedupe_items(api_items)

                links = page.locator("a[href*='media.anonyig.com/get']")
                dom_items: List[dict] = []
                for idx in range(links.count()):
                    href = links.nth(idx).get_attribute("href")
                    if not href:
                        continue
                    candidate = urljoin(page.url, href)
                    if not _is_likely_media_url(candidate):
                        continue
                    dom_items.append(
                        {
                            "provider": "anonyig",
                            "category": MISSION_CATEGORY,
                            "username": clean_username,
                            "instagram_url": "",
                            "download_url": candidate,
                            "media_type": _infer_media_type_from_url(candidate),
                            "media_fingerprint": _extract_media_fingerprint_from_url(candidate),
                        }
                    )

                return _dedupe_items(dom_items)
            finally:
                browser.close()
    except KeyboardInterrupt:
        return []
    except Exception:
        return []
