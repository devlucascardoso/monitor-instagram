import os

import pytest

from monitor_instagram.extractors.anonyig import extract_items_anonyig_posts_playwright_diagnostic


@pytest.mark.smoke
@pytest.mark.skipif(
    os.environ.get("RUN_SMOKE_POSTS_KNOWN") != "1",
    reason="set RUN_SMOKE_POSTS_KNOWN=1 to validate the known ocriptomestre post",
)
def test_anonyig_posts_known_ocriptomestre_caption():
    items, error = extract_items_anonyig_posts_playwright_diagnostic(
        username="ocriptomestre",
        posts_config={"lookback_days": 1000, "max_pages": 5, "max_items_per_profile": 100},
        headless=True,
        timeout_ms=45000,
    )
    assert error is None
    known = [item for item in items if item.get("shortcode") == "C-FcGWZx0eU"]
    assert known, "expected known post C-FcGWZx0eU in extracted posts"
    caption = known[0]["caption"]
    assert "Bahamas e a vida pós Wall Street!" in caption
    assert "Live life without fear (Viva a vida sem medo)" in caption
    assert "Never let your fear decide your future (Nunca deixe o medo ditar o seu futuro)" in caption
    assert "Obrigado Deus" in caption
    assert "#bahamas #bitcoin #cripto #familia #ethereum #solana #investimentos" in caption
