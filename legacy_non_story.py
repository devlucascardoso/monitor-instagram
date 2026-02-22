"""
Isolated legacy area for non-story categories (posts/reels/highlights).

Mission scope is currently stories-only. Non-story flows were intentionally
removed from the active runtime path to reduce complexity and operational risk.
"""

LEGACY_CATEGORIES = ("posts", "reels", "highlights")


def extract_items_posts_reels_with_discovery(*args, **kwargs):
    raise RuntimeError(
        "Legacy non-story flow is isolated and disabled in stories-only mode."
    )


def extract_items_instasaved_by_link(*args, **kwargs):
    raise RuntimeError(
        "Legacy non-story flow is isolated and disabled in stories-only mode."
    )
