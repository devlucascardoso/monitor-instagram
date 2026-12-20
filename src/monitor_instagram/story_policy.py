from .config_runtime import MISSION_CATEGORY

TRUSTED_STORY_SOURCES = {
    "anonyig_api_stories",
    "instasaved_api_stories",
    "storynavigation_api_stories",
    "sssinstagram_api_stories",
}


def classify_story_item_acceptance(item: dict) -> tuple[bool, str]:
    category = str(item.get("category", "")).strip().lower()
    if category != MISSION_CATEGORY:
        return False, "ignored_non_story_category"

    source = str(item.get("source", "")).strip().lower()
    if source not in TRUSTED_STORY_SOURCES:
        return False, "ignored_untrusted_story_source"

    return True, ""
