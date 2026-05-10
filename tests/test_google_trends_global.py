from __future__ import annotations

import asyncio
import json
from pathlib import Path
from uuid import uuid4

from app.scrapers.google_trends_browser import GoogleTrendsBrowserResult, parse_i0ofe_trends_from_text
from app.scrapers.google_trends_global import (
    collect_google_trends_global,
    normalize_capture_dir,
    parse_regions_arg,
)


def sample_i0ofe_payload(keyword: str = "Sample Trend") -> str:
    inner = json.dumps(
        {
            "default": {
                "items": [
                    {
                        "query": keyword,
                        "started_at_unix": 1778400000,
                        "ended_at_unix": 1778403600,
                        "searchVolume": "100K+",
                        "score": 91,
                        "relatedQueries": [{"query": "related one"}, {"query": "related two"}],
                        "categoryIds": [16, "22"],
                        "entity": {"mid": "/m/example", "name": "Example Entity", "type": "Topic"},
                    }
                ]
            }
        }
    )
    return ")]}'\n" + json.dumps([[["i0OFE", inner, None, "generic"]]])


def make_result(region: str, capture_dir: Path, useful: int = 1) -> GoogleTrendsBrowserResult:
    return GoogleTrendsBrowserResult(
        region=region,
        page_url=f"https://trends.google.com/trending?geo={region}",
        capture_dir=capture_dir,
        total_responses_seen=3,
        useful_responses_saved=useful,
        useful_response_urls=["https://trends.google.com/_/TrendsUi/data/batchexecute"],
        parser_extracted_count=1,
        i0ofe_payload_found=True,
        page_failed_to_load=False,
        recovery_attempted=False,
        recovery_actions=[],
        errors=[],
    )


def test_i0ofe_parser_output() -> None:
    trends = parse_i0ofe_trends_from_text(sample_i0ofe_payload("Parser Trend"), region="IN")

    assert trends[0]["keyword"] == "Parser Trend"
    assert trends[0]["region"] == "IN"
    assert trends[0]["started_at_unix"] == 1778400000
    assert trends[0]["ended_at_unix"] == 1778403600
    assert trends[0]["search_volume"] == "100K+"
    assert trends[0]["score"] == 91
    assert trends[0]["related_queries"] == ["related one", "related two"]
    assert trends[0]["category_ids"] == [16, 22]
    assert trends[0]["entities"][0]["name"] == "Example Entity"
    assert trends[0]["normalized_keyword"] == "parser trend"
    assert trends[0]["captured_at"]


def test_normalized_json_output() -> None:
    root = Path("data/test_global_normalized") / uuid4().hex
    capture_dir = root / "captured" / "IN" / "20260510T000000Z"
    capture_dir.mkdir(parents=True)
    (capture_dir / "response_001.txt").write_text(sample_i0ofe_payload("JSON Trend"), encoding="utf-8")

    normalized_path, trends = normalize_capture_dir(
        region="IN",
        capture_dir=capture_dir,
        normalized_root=root / "normalized",
    )

    written = json.loads(normalized_path.read_text(encoding="utf-8"))
    assert normalized_path.name == "20260510T000000Z.json"
    assert trends[0]["keyword"] == "JSON Trend"
    assert written[0]["normalized_keyword"] == "json trend"


def test_global_region_loop() -> None:
    async def run() -> None:
        root = Path("data/test_global_loop") / uuid4().hex
        calls: list[str] = []

        async def fake_collector(region: str) -> GoogleTrendsBrowserResult:
            calls.append(region)
            capture_dir = root / "captured" / region / f"20260510T00000{len(calls)}Z"
            capture_dir.mkdir(parents=True)
            (capture_dir / "response_001.txt").write_text(sample_i0ofe_payload(f"{region} Trend"), encoding="utf-8")
            return make_result(region, capture_dir)

        result = await collect_google_trends_global(
            regions=parse_regions_arg("IN,US,AE"),
            collector_factory=fake_collector,
            normalized_root=root / "normalized",
            delay_range_seconds=(0, 0),
        )

        assert calls == ["IN", "US", "AE"]
        assert result.regions_completed == 3
        assert [item.normalized_count for item in result.results] == [1, 1, 1]

    asyncio.run(run())


def test_failed_region_does_not_stop_others() -> None:
    async def run() -> None:
        root = Path("data/test_global_failure") / uuid4().hex
        calls: list[str] = []

        async def fake_collector(region: str) -> GoogleTrendsBrowserResult:
            calls.append(region)
            if region == "US":
                raise RuntimeError("blocked")
            capture_dir = root / "captured" / region / f"20260510T00000{len(calls)}Z"
            capture_dir.mkdir(parents=True)
            (capture_dir / "response_001.txt").write_text(sample_i0ofe_payload(f"{region} Trend"), encoding="utf-8")
            return make_result(region, capture_dir)

        result = await collect_google_trends_global(
            regions=["IN", "US", "GB"],
            collector_factory=fake_collector,
            normalized_root=root / "normalized",
            delay_range_seconds=(0, 0),
        )

        assert calls == ["IN", "US", "GB"]
        assert result.regions_completed == 2
        assert result.regions_failed == 1
        assert result.results[1].region == "US"
        assert result.results[1].success is False
        assert result.results[2].normalized_count == 1

    asyncio.run(run())
