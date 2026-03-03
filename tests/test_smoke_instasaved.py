import os

import pytest

from monitor_instagram.extractors.instasaved import extract_items_instasaved_stories_api


@pytest.mark.smoke
@pytest.mark.skipif(
    os.environ.get("RUN_SMOKE_INSTASAVED") != "1",
    reason="set RUN_SMOKE_INSTASAVED=1 to run instasaved smoke tests",
)
def test_instasaved_smoke_extracts_links():
    items, error = extract_items_instasaved_stories_api(
        username=os.environ.get("SMOKE_USERNAME", "example_profile"),
        timeout_s=30,
        retries=2,
    )
    assert error is None, f"instasaved extractor returned error: {error}"
    assert isinstance(items, list)
    assert all("download_url" in item for item in items)
