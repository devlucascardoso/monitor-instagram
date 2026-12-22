"""Data model and metadata helpers for Instagram Reels."""

from typing import Iterable, Literal, NotRequired, TypedDict

REELS_CATEGORY: Literal["reels"] = "reels"
REEL_METADATA_STATUS_VALUES = ("downloaded", "failed", "skipped_seen")


class ReelMediaItem(TypedDict):
    provider: str
    category: Literal["reels"]
    username: str
    reel_id: str
    taken_at: str
    instagram_url: str
    download_url: str
    media_type: str
    media_fingerprint: str
    caption: str
    shortcode: str
    owner: NotRequired[str]
    coauthors: NotRequired[list[str]]
    authors: NotRequired[list[str]]


class ReelMetadata(TypedDict):
    provider: str
    category: Literal["reels"]
    username: str
    reel_id: str
    shortcode: str
    instagram_url: str
    taken_at: str
    caption: str
    owner: str
    coauthors: list[str]
    authors: list[str]
    filename: str
    media_type: str
    status: str


def build_reel_media_filename(username: str, reel_id: str, extension: str) -> str:
    """Return the target filename for one reel video asset.

    Example: build_reel_media_filename("alice", "999", ".mp4") == "alice_reels_999.mp4"
    """
    clean_username = username.strip()
    clean_reel_id = reel_id.strip()
    if not clean_username or not clean_reel_id:
        raise ValueError(
            f"reel media identity invalid: {(username, reel_id)!r}. "
            "Expected non-empty username and reel_id"
        )
    clean_ext = extension if extension.startswith(".") else f".{extension}"
    return f"{clean_username}_{REELS_CATEGORY}_{clean_reel_id}{clean_ext}"


def build_reel_metadata_filename(username: str, reel_id: str) -> str:
    """Return the metadata JSON filename for one reel.

    Example: build_reel_metadata_filename("alice", "999") == "alice_reels_999.json"
    """
    clean_username = username.strip()
    clean_reel_id = reel_id.strip()
    if not clean_username or not clean_reel_id:
        raise ValueError(
            f"reel metadata identity invalid: {(username, reel_id)!r}. "
            "Expected non-empty username and reel_id"
        )
    return f"{clean_username}_{REELS_CATEGORY}_{clean_reel_id}.json"


def build_reel_metadata(item: ReelMediaItem, *, filename: str, status: str) -> ReelMetadata:
    """Build the metadata JSON payload for one reel item.

    Example: build_reel_metadata(item, filename="alice_reels_999.mp4", status="downloaded")
    """
    if status not in REEL_METADATA_STATUS_VALUES:
        raise ValueError(
            f"reel media status invalid: {status!r}. Expected one of {REEL_METADATA_STATUS_VALUES}"
        )
    owner = item.get("owner", "")
    authors = item.get("authors") or _dedupe_reel_authors([owner, *item.get("coauthors", []), item["username"]])
    return {
        "provider": item["provider"],
        "category": REELS_CATEGORY,
        "username": item["username"],
        "reel_id": item["reel_id"],
        "shortcode": item["shortcode"],
        "instagram_url": item["instagram_url"],
        "taken_at": item["taken_at"],
        "caption": item["caption"],
        "owner": owner,
        "coauthors": list(item.get("coauthors", [])),
        "authors": list(authors),
        "filename": filename,
        "media_type": item["media_type"],
        "status": status,
    }


def _dedupe_reel_authors(usernames: Iterable[str]) -> list[str]:
    out: list[str] = []
    for username in usernames:
        clean = username.strip()
        if clean and clean not in out:
            out.append(clean)
    return out
