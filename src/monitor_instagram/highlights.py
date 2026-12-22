"""Data model and album/metadata helpers for Instagram Highlights."""

import re
from typing import Literal, TypedDict

HIGHLIGHTS_CATEGORY: Literal["highlights"] = "highlights"
HIGHLIGHT_METADATA_STATUS_VALUES = ("downloaded", "failed", "skipped_seen")
_UNSAFE_FOLDER_CHARS = re.compile(r"[^a-zA-Z0-9_-]+")


class HighlightMediaItem(TypedDict):
    provider: str
    category: Literal["highlights"]
    username: str
    highlight_id: str
    title: str
    cover_url: str
    owner: str
    item_id: str
    taken_at: str
    download_url: str
    media_type: str
    media_fingerprint: str


class HighlightMetadataItemEntry(TypedDict):
    item_id: str
    filename: str
    media_type: str
    taken_at: str
    status: str


class HighlightMetadata(TypedDict):
    provider: str
    category: Literal["highlights"]
    username: str
    highlight_id: str
    title: str
    cover_url: str
    owner: str
    items: list[HighlightMetadataItemEntry]


def sanitize_album_folder(title: str, highlight_id: str) -> str:
    """Return a filesystem-safe folder name for a highlight album.

    Example: sanitize_album_folder("Viagem 2026!", "hl_123") == "viagem_2026_hl_123"
    """
    clean_id = _UNSAFE_FOLDER_CHARS.sub("_", highlight_id.strip()).strip("_").lower()
    if not clean_id:
        raise ValueError(f"highlight_id invalid: {highlight_id!r}. Expected non-empty identifier")
    slug = _UNSAFE_FOLDER_CHARS.sub("_", title.strip()).strip("_").lower()
    return f"{slug}_{clean_id}" if slug else clean_id


def build_highlight_media_filename(username: str, highlight_id: str, item_id: str, extension: str) -> str:
    """Return a Windows-safe target filename for one highlight media item.

    Example: build_highlight_media_filename("alice", "highlight:1798", "it:1", ".jpg") == "alice_highlight_1798_it_1.jpg"
    """
    clean_user = username.strip()
    clean_hl = _UNSAFE_FOLDER_CHARS.sub("_", highlight_id.strip()).strip("_")
    clean_item = _UNSAFE_FOLDER_CHARS.sub("_", item_id.strip()).strip("_")
    if not clean_user or not clean_hl or not clean_item:
        raise ValueError(
            f"highlight media identity invalid: {(username, highlight_id, item_id)!r}. "
            "Expected non-empty username, highlight_id, and item_id"
        )
    clean_ext = extension if extension.startswith(".") else f".{extension}"
    return f"{clean_user}_{clean_hl}_{clean_item}{clean_ext}"


def build_highlight_metadata(
    items: list[HighlightMediaItem], statuses_by_item_id: dict[str, tuple[str, str]]
) -> HighlightMetadata:
    """Build album-level metadata JSON for one highlight.

    Example: build_highlight_metadata([item], {"it1": ("alice_hl1_it1.jpg", "downloaded")})
    """
    if not items:
        raise ValueError("highlight metadata items invalid: []. Expected at least one media item")
    first = items[0]
    entries: list[HighlightMetadataItemEntry] = []
    for item in items:
        filename, status = statuses_by_item_id.get(item["item_id"], ("", "failed"))
        if status not in HIGHLIGHT_METADATA_STATUS_VALUES:
            raise ValueError(
                f"highlight media status invalid: {status!r}. Expected one of {HIGHLIGHT_METADATA_STATUS_VALUES}"
            )
        entries.append(
            {
                "item_id": item["item_id"],
                "filename": filename,
                "media_type": item["media_type"],
                "taken_at": item["taken_at"],
                "status": status,
            }
        )
    return {
        "provider": first["provider"],
        "category": HIGHLIGHTS_CATEGORY,
        "username": first["username"],
        "highlight_id": first["highlight_id"],
        "title": first["title"],
        "cover_url": first["cover_url"],
        "owner": first["owner"],
        "items": entries,
    }
