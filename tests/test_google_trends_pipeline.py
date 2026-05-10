from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from uuid import uuid4

from app.scrapers.google_trends_pipeline import (
    build_google_trends_all,
    build_google_trends_daily,
    build_google_trends_exports,
    build_google_trends_index,
    build_google_trends_monthly,
    build_google_trends_weekly,
    dedupe_trends,
)


def trend(keyword: str, region: str = "IN", volume: int = 100, captured_at: str = "2026-05-10T00:00:00+00:00") -> dict:
    return {
        "keyword": keyword,
        "region": region,
        "started_at_unix": 1778333400,
        "ended_at_unix": None,
        "search_volume": volume,
        "score": 100,
        "related_queries": [f"{keyword} related"],
        "category_ids": [17],
        "entities": [],
        "normalized_keyword": keyword.lower(),
        "captured_at": captured_at,
    }


def test_daily_file_generation() -> None:
    root = Path("data/test_pipeline") / uuid4().hex
    normalized = root / "normalized"
    (normalized / "IN").mkdir(parents=True)
    (normalized / "US").mkdir(parents=True)
    (normalized / "IN" / "latest.json").write_text(json.dumps([trend("Cricket")]), encoding="utf-8")
    (normalized / "US" / "latest.json").write_text(json.dumps([trend("UFC", "US")]), encoding="utf-8")

    path, payload = build_google_trends_daily(
        build_date=date(2026, 5, 10),
        normalized_root=normalized,
        daily_root=root / "daily",
    )

    assert path.name == "2026-05-10.json"
    assert (root / "daily" / "latest.json").exists()
    assert payload["region_count"] == 2
    assert payload["total_trends"] == 2
    assert payload["regions"]["IN"]["trend_count"] == 1


def test_deduplication_keeps_highest_volume_latest_capture_and_merges_lists() -> None:
    merged = dedupe_trends(
        [
            trend("Cricket", volume=100, captured_at="2026-05-10T00:00:00+00:00"),
            {
                **trend("Cricket", volume=200, captured_at="2026-05-11T00:00:00+00:00"),
                "related_queries": ["scorecard"],
                "category_ids": [17, 20],
            },
        ]
    )

    assert len(merged) == 1
    assert merged[0]["search_volume"] == 200
    assert merged[0]["captured_at"] == "2026-05-11T00:00:00+00:00"
    assert set(merged[0]["related_queries"]) == {"Cricket related", "scorecard"}
    assert set(merged[0]["category_ids"]) == {17, 20}


def test_weekly_and_monthly_aggregation() -> None:
    root = Path("data/test_pipeline") / uuid4().hex
    daily = root / "daily"
    daily.mkdir(parents=True)
    payload_1 = {
        "date": "2026-05-10",
        "regions": {"IN": {"trend_count": 1, "trends": [trend("Cricket", volume=100)]}},
    }
    payload_2 = {
        "date": "2026-05-11",
        "regions": {"IN": {"trend_count": 1, "trends": [trend("Cricket", volume=300)]}},
    }
    (daily / "2026-05-10.json").write_text(json.dumps(payload_1), encoding="utf-8")
    (daily / "2026-05-11.json").write_text(json.dumps(payload_2), encoding="utf-8")

    weekly_path, weekly_payload = build_google_trends_weekly(
        build_date=date(2026, 5, 11),
        daily_root=daily,
        weekly_root=root / "weekly",
    )
    monthly_path, monthly_payload = build_google_trends_monthly(
        build_date=date(2026, 5, 11),
        daily_root=daily,
        monthly_root=root / "monthly",
    )

    assert weekly_path.name == "2026-20.json"
    assert weekly_payload["total_trends"] == 1
    assert weekly_payload["trends"][0]["search_volume"] == 300
    assert monthly_path.name == "2026-05.json"
    assert monthly_payload["total_trends"] == 1


def test_jsonl_export_and_index_generation() -> None:
    root = Path("data/test_pipeline") / uuid4().hex
    daily = root / "daily"
    normalized = root / "normalized"
    (normalized / "IN").mkdir(parents=True)
    (normalized / "IN" / "latest.json").write_text(json.dumps([trend("Cricket")]), encoding="utf-8")
    build_google_trends_daily(
        build_date=date(2026, 5, 10),
        normalized_root=normalized,
        daily_root=daily,
    )

    csv_path, jsonl_path, trends = build_google_trends_exports(
        daily_root=daily,
        exports_root=root / "exports",
    )
    index_path, index_payload = build_google_trends_index(
        normalized_root=normalized,
        daily_root=daily,
        weekly_root=root / "weekly",
        monthly_root=root / "monthly",
        exports_root=root / "exports",
        indexes_root=root / "indexes",
    )

    assert csv_path.name == "latest_global.csv"
    assert jsonl_path.name == "latest_global_ai.jsonl"
    assert len(trends) == 1
    line = json.loads(jsonl_path.read_text(encoding="utf-8").splitlines()[0])
    assert line["id"] == "IN:cricket"
    assert line["related_queries"] == ["Cricket related"]
    assert index_path.name == "latest_global.json"
    assert index_payload["region_latest_files"]["IN"].endswith("normalized/IN/latest.json")


def test_build_all_creates_outputs() -> None:
    root = Path("data/test_pipeline") / uuid4().hex
    normalized = root / "normalized"
    (normalized / "IN").mkdir(parents=True)
    (normalized / "IN" / "latest.json").write_text(json.dumps([trend("Cricket")]), encoding="utf-8")

    result = build_google_trends_all(
        build_date=date(2026, 5, 10),
        normalized_root=normalized,
        daily_root=root / "daily",
        weekly_root=root / "weekly",
        monthly_root=root / "monthly",
        exports_root=root / "exports",
        indexes_root=root / "indexes",
    )

    assert result.daily_path and result.daily_path.exists()
    assert result.weekly_path and result.weekly_path.exists()
    assert result.monthly_path and result.monthly_path.exists()
    assert result.csv_path and result.csv_path.exists()
    assert result.jsonl_path and result.jsonl_path.exists()
    assert result.index_path and result.index_path.exists()
    assert result.total_trends == 1
