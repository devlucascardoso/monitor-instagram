from typing import Iterable, Literal, NotRequired, TypedDict


POSTS_CATEGORY: Literal["posts"] = "posts"
POST_METADATA_STATUS_VALUES = ("downloaded", "failed", "skipped_seen")


class PostMediaItem(TypedDict):
    provider: str
    category: Literal["posts"]
    username: str
    post_id: str
    media_index: int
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
    is_pinned: NotRequired[bool]


class PostMetadataMediaEntry(TypedDict):
    media_index: int
    filename: str
    media_type: str
    status: str


class PostMetadata(TypedDict):
    provider: str
    category: Literal["posts"]
    username: str
    post_id: str
    shortcode: str
    instagram_url: str
    taken_at: str
    caption: str
    owner: str
    coauthors: list[str]
    authors: list[str]
    media: list[PostMetadataMediaEntry]


def build_post_metadata_filename(username: str, post_id: str) -> str:
    """Return the metadata filename for a profile post.

    Example: build_post_metadata_filename("alice", "123") == "alice_posts_123.json"
    """
    clean_username = username.strip()
    clean_post_id = post_id.strip()
    if not clean_username or not clean_post_id:
        raise ValueError(
            f"post metadata identity invalid: {(username, post_id)!r}. "
            "Expected non-empty username and post_id"
        )
    return f"{clean_username}_{POSTS_CATEGORY}_{clean_post_id}.json"


def build_post_media_filename(username: str, post_id: str, media_index: int, extension: str) -> str:
    """Return the target filename for one post media asset.

    Example: build_post_media_filename("alice", "123", 1, ".jpg") == "alice_posts_123_1.jpg"
    """
    if media_index < 1:
        raise ValueError(f"media_index invalid: {media_index!r}. Expected integer >= 1")
    if not username.strip() or not post_id.strip():
        raise ValueError(
            f"post media identity invalid: {(username, post_id)!r}. "
            "Expected non-empty username and post_id"
        )
    clean_extension = extension if extension.startswith(".") else f".{extension}"
    return f"{username.strip()}_{POSTS_CATEGORY}_{post_id.strip()}_{media_index}{clean_extension}"


def group_post_media_items_by_post(items: Iterable[PostMediaItem]) -> dict[str, list[PostMediaItem]]:
    """Group post media items by post_id while preserving input order.

    Example: group_post_media_items_by_post([item])["123"] == [item]
    """
    grouped: dict[str, list[PostMediaItem]] = {}
    for item in items:
        post_id = item["post_id"].strip()
        if not post_id:
            raise ValueError(f"post_id invalid: {item['post_id']!r}. Expected non-empty string")
        grouped.setdefault(post_id, []).append(item)
    return grouped


def build_post_metadata(items: list[PostMediaItem], filenames_by_index: dict[int, tuple[str, str]]) -> PostMetadata:
    """Build the metadata JSON payload for one post.

    Example: build_post_metadata([item], {1: ("alice_posts_123_1.jpg", "downloaded")})
    """
    if not items:
        raise ValueError("post metadata items invalid: []. Expected at least one media item")
    first = items[0]
    return {
        "provider": first["provider"],
        "category": POSTS_CATEGORY,
        "username": first["username"],
        "post_id": first["post_id"],
        "shortcode": first["shortcode"],
        "instagram_url": first["instagram_url"],
        "taken_at": first["taken_at"],
        "caption": first["caption"],
        "owner": first.get("owner", ""),
        "coauthors": first.get("coauthors", []),
        "authors": first.get("authors", _dedupe_post_authors([first.get("owner", ""), first["username"]])),
        "media": _build_post_metadata_media(items, filenames_by_index),
    }


def _dedupe_post_authors(usernames: Iterable[str]) -> list[str]:
    out: list[str] = []
    for username in usernames:
        clean_username = username.strip()
        if clean_username and clean_username not in out:
            out.append(clean_username)
    return out


def _build_post_metadata_media(
    items: list[PostMediaItem], filenames_by_index: dict[int, tuple[str, str]]
) -> list[PostMetadataMediaEntry]:
    entries: list[PostMetadataMediaEntry] = []
    for item in sorted(items, key=lambda candidate: candidate["media_index"]):
        filename, status = filenames_by_index.get(item["media_index"], ("", "failed"))
        if status not in POST_METADATA_STATUS_VALUES:
            raise ValueError(
                f"post media status invalid: {status!r}. "
                f"Expected one of {POST_METADATA_STATUS_VALUES}"
            )
        entries.append(
            {
                "media_index": item["media_index"],
                "filename": filename,
                "media_type": item["media_type"],
                "status": status,
            }
        )
    return entries
