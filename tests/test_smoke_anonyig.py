import os

import pytest

from monitor_instagram.instagram_downloader import extract_items_anonyig_playwright


@pytest.mark.smoke
@pytest.mark.skipif(os.environ.get("RUN_SMOKE") != "1", reason="set RUN_SMOKE=1 to run smoke tests")
def test_anonyig_smoke_extracts_links():
    items = extract_items_anonyig_playwright(
        username=os.environ.get("SMOKE_USERNAME", "example_profile"),
        category="stories",
        headless=True,
        timeout_ms=30000,
    )
    assert isinstance(items, list)
    assert all("download_url" in x for x in items)
