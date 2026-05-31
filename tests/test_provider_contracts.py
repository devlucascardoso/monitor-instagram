import json
from pathlib import Path

from monitor_instagram.extractors.anonyig import _extract_items_from_anonyig_story_payload
from monitor_instagram.extractors.common import _dedupe_items
from monitor_instagram.extractors.instasaved import _extract_items_from_instasaved_story_payload


FIXTURES_DIR = Path(__file__).parent / "fixtures" / "providers"


def _read_json(path: Path) -> dict:
    with path.open("r", encoding="utf-8") as file:
        return json.load(file)


def test_instasaved_contract_parser_with_fixture_payload():
    payload = _read_json(FIXTURES_DIR / "instasaved_story_payload.json")
    items, error = _extract_items_from_instasaved_story_payload(payload, "@Example_User")

    assert error is None
    assert len(items) == 2
    assert all(item["provider"] == "instasaved" for item in items)
    assert all(item["category"] == "stories" for item in items)
    assert all(item["username"] == "Example_User" for item in items)
    assert all(item["source"] == "instasaved_api_stories" for item in items)
    assert all(item["download_url"].startswith("http") for item in items)
    assert {item["story_pk"] for item in items} == {"3837644797574432947", "7777777777777777"}


def test_anonyig_contract_parser_with_fixture_payload():
    payload = _read_json(FIXTURES_DIR / "anonyig_story_payload.json")
    items = _extract_items_from_anonyig_story_payload(payload, "@Example_User")

    assert len(items) == 2
    assert all(item["provider"] == "anonyig" for item in items)
    assert all(item["category"] == "stories" for item in items)
    assert all(item["username"] == "Example_User" for item in items)
    assert all(item["source"] == "anonyig_api_stories" for item in items)
    assert all(item["download_url"].startswith("http") for item in items)
    assert {item["story_pk"] for item in items} == {"3837644797574432947", "9999999999999999"}
    assert {item["media_type"] for item in items} == {"image", "video"}


def test_cross_provider_dedupe_contract_keeps_unique_stories():
    instasaved_payload = _read_json(FIXTURES_DIR / "instasaved_story_payload.json")
    anonyig_payload = _read_json(FIXTURES_DIR / "anonyig_story_payload.json")

    instasaved_items, error = _extract_items_from_instasaved_story_payload(instasaved_payload, "example")
    assert error is None
    anonyig_items = _extract_items_from_anonyig_story_payload(anonyig_payload, "example")

    merged = _dedupe_items(instasaved_items + anonyig_items)
    assert len(merged) == 3
    assert {item.get("story_pk") for item in merged} == {"3837644797574432947", "7777777777777777", "9999999999999999"}
