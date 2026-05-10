from __future__ import annotations

import json
import shutil
from pathlib import Path
from uuid import uuid4

from app.scrapers.google_trends_browser import (
    CapturedResponse,
    is_useful_google_trends_response,
    parse_captured_google_trends_payload,
    strip_xssi_prefix,
    write_manifest,
)


def test_strip_xssi_prefix() -> None:
    text = ")]}'\n{\"default\": {\"trending\": true}}"

    assert strip_xssi_prefix(text) == "{\"default\": {\"trending\": true}}"


def test_recursive_json_search_finds_nested_trend_objects() -> None:
    payload = {
        "outer": {
            "items": [
                {"name": "ignore"},
                {
                    "query": "test trend",
                    "searchVolume": "100K+",
                    "entity": {"name": "Example"},
                },
            ]
        }
    }

    results = parse_captured_google_trends_payload(json.dumps(payload))

    assert any(item.get("query") == "test trend" for item in results)


def test_useful_response_detection() -> None:
    assert is_useful_google_trends_response('{"searchVolume":"50K+"}')
    assert is_useful_google_trends_response(")]}'\n[]")
    assert not is_useful_google_trends_response('{"message":"plain response"}')


def test_manifest_creation() -> None:
    capture_dir = Path("data/test_google_trends_manifest") / uuid4().hex / "IN" / "20260510T000000Z"

    try:
        manifest_path = write_manifest(
            capture_dir=capture_dir,
            region="IN",
            page_url="https://trends.google.com/trending?geo=IN",
            started_at="2026-05-10T00:00:00+00:00",
            finished_at="2026-05-10T00:00:10+00:00",
            total_responses_seen=2,
            useful_responses_saved=1,
            captured_responses=[
                CapturedResponse(
                    url="https://trends.google.com/example",
                    status=200,
                    content_type="application/json",
                    filename="response_001.txt",
                )
            ],
            errors=[],
        )

        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

        assert manifest["region"] == "IN"
        assert manifest["useful_responses_saved"] == 1
        assert manifest["captured_responses"][0]["filename"] == "response_001.txt"
    finally:
        shutil.rmtree(capture_dir.parents[2], ignore_errors=True)
