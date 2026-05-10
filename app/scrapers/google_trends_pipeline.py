from __future__ import annotations

import csv
import json
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from app.scrapers.google_trends_global import DEFAULT_NORMALIZED_ROOT


DEFAULT_DAILY_ROOT = Path("data/google_trends_daily")
DEFAULT_WEEKLY_ROOT = Path("data/google_trends_weekly")
DEFAULT_MONTHLY_ROOT = Path("data/google_trends_monthly")
DEFAULT_EXPORTS_ROOT = Path("data/google_trends_exports")
DEFAULT_INDEXES_ROOT = Path("data/indexes")


@dataclass(frozen=True)
class PipelineBuildResult:
    daily_path: Path | None = None
    weekly_path: Path | None = None
    monthly_path: Path | None = None
    csv_path: Path | None = None
    jsonl_path: Path | None = None
    index_path: Path | None = None
    total_trends: int = 0


def today_utc() -> date:
    return datetime.now(UTC).date()


def iso_now() -> str:
    return datetime.now(UTC).isoformat()


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, payload: Any) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return path


def trend_identity(trend: dict[str, Any]) -> str:
    region = str(trend.get("region") or "").upper()
    keyword = trend.get("normalized_keyword") or trend.get("keyword") or ""
    normalized = re.sub(r"\s+", " ", str(keyword)).strip().lower()
    return f"{region}:{normalized}"


def volume_value(value: Any) -> int:
    if value is None:
        return 0
    if isinstance(value, bool):
        return 0
    if isinstance(value, (int, float)):
        return int(value)
    text = str(value).upper().replace(",", "").strip()
    multiplier = 1
    if text.endswith("K+"):
        multiplier = 1_000
    elif text.endswith("M+"):
        multiplier = 1_000_000
    digits = re.sub(r"[^\d]", "", text)
    return int(digits) * multiplier if digits else 0


def unique_list(values: list[Any]) -> list[Any]:
    seen: set[str] = set()
    unique: list[Any] = []
    for value in values:
        key = json.dumps(value, sort_keys=True, ensure_ascii=False) if isinstance(value, dict) else str(value)
        if key in seen:
            continue
        seen.add(key)
        unique.append(value)
    return unique


def merge_trends(existing: dict[str, Any], incoming: dict[str, Any]) -> dict[str, Any]:
    merged = dict(existing)
    if volume_value(incoming.get("search_volume")) > volume_value(existing.get("search_volume")):
        merged["search_volume"] = incoming.get("search_volume")
    if str(incoming.get("captured_at") or "") >= str(existing.get("captured_at") or ""):
        for key, value in incoming.items():
            if key not in {"related_queries", "category_ids", "search_volume"}:
                merged[key] = value
    merged["related_queries"] = unique_list(
        list(existing.get("related_queries") or []) + list(incoming.get("related_queries") or [])
    )
    merged["category_ids"] = unique_list(
        list(existing.get("category_ids") or []) + list(incoming.get("category_ids") or [])
    )
    return merged


def dedupe_trends(trends: list[dict[str, Any]]) -> list[dict[str, Any]]:
    deduped: dict[str, dict[str, Any]] = {}
    for trend in trends:
        key = trend_identity(trend)
        if key.endswith(":"):
            continue
        if key in deduped:
            deduped[key] = merge_trends(deduped[key], trend)
        else:
            deduped[key] = dict(trend)
    return list(deduped.values())


def iter_region_latest_files(normalized_root: Path = DEFAULT_NORMALIZED_ROOT) -> list[Path]:
    if not normalized_root.exists():
        return []
    return sorted(path for path in normalized_root.glob("*/latest.json") if path.is_file())


def build_google_trends_daily(
    *,
    build_date: date | None = None,
    normalized_root: Path = DEFAULT_NORMALIZED_ROOT,
    daily_root: Path = DEFAULT_DAILY_ROOT,
) -> tuple[Path, dict[str, Any]]:
    build_date = build_date or today_utc()
    regions: dict[str, dict[str, Any]] = {}
    total_trends = 0

    for latest_path in iter_region_latest_files(normalized_root):
        region = latest_path.parent.name.upper()
        try:
            trends = read_json(latest_path)
        except Exception:
            trends = []
        if not isinstance(trends, list):
            trends = []
        for trend in trends:
            if isinstance(trend, dict):
                trend["region"] = str(trend.get("region") or region).upper()
        regions[region] = {
            "trend_count": len(trends),
            "trends": trends,
        }
        total_trends += len(trends)

    payload = {
        "date": build_date.isoformat(),
        "generated_at": iso_now(),
        "region_count": len(regions),
        "total_trends": total_trends,
        "regions": regions,
    }
    dated_path = write_json(daily_root / f"{build_date.isoformat()}.json", payload)
    write_json(daily_root / "latest.json", payload)
    return dated_path, payload


def _daily_files_for_week(target_date: date, daily_root: Path) -> list[Path]:
    iso_year, iso_week, _ = target_date.isocalendar()
    files: list[Path] = []
    for path in sorted(daily_root.glob("*.json")):
        if path.name == "latest.json":
            continue
        try:
            file_date = date.fromisoformat(path.stem)
        except ValueError:
            continue
        year, week, _ = file_date.isocalendar()
        if year == iso_year and week == iso_week:
            files.append(path)
    return files


def _daily_files_for_month(target_date: date, daily_root: Path) -> list[Path]:
    files: list[Path] = []
    for path in sorted(daily_root.glob("*.json")):
        if path.name == "latest.json":
            continue
        try:
            file_date = date.fromisoformat(path.stem)
        except ValueError:
            continue
        if file_date.year == target_date.year and file_date.month == target_date.month:
            files.append(path)
    return files


def _trends_from_daily_files(paths: list[Path]) -> list[dict[str, Any]]:
    trends: list[dict[str, Any]] = []
    for path in paths:
        try:
            payload = read_json(path)
        except Exception:
            continue
        regions = payload.get("regions", {}) if isinstance(payload, dict) else {}
        for region_payload in regions.values():
            for trend in region_payload.get("trends", []):
                if isinstance(trend, dict):
                    trends.append(trend)
    return trends


def build_google_trends_weekly(
    *,
    build_date: date | None = None,
    daily_root: Path = DEFAULT_DAILY_ROOT,
    weekly_root: Path = DEFAULT_WEEKLY_ROOT,
) -> tuple[Path, dict[str, Any]]:
    build_date = build_date or today_utc()
    iso_year, iso_week, _ = build_date.isocalendar()
    trends = dedupe_trends(_trends_from_daily_files(_daily_files_for_week(build_date, daily_root)))
    payload = {
        "week": f"{iso_year}-{iso_week:02d}",
        "generated_at": iso_now(),
        "total_trends": len(trends),
        "trends": trends,
    }
    weekly_path = write_json(weekly_root / f"{iso_year}-{iso_week:02d}.json", payload)
    write_json(weekly_root / "latest.json", payload)
    return weekly_path, payload


def build_google_trends_monthly(
    *,
    build_date: date | None = None,
    daily_root: Path = DEFAULT_DAILY_ROOT,
    monthly_root: Path = DEFAULT_MONTHLY_ROOT,
) -> tuple[Path, dict[str, Any]]:
    build_date = build_date or today_utc()
    month_key = f"{build_date.year}-{build_date.month:02d}"
    trends = dedupe_trends(_trends_from_daily_files(_daily_files_for_month(build_date, daily_root)))
    payload = {
        "month": month_key,
        "generated_at": iso_now(),
        "total_trends": len(trends),
        "trends": trends,
    }
    monthly_path = write_json(monthly_root / f"{month_key}.json", payload)
    write_json(monthly_root / "latest.json", payload)
    return monthly_path, payload


def latest_daily_trends(daily_root: Path = DEFAULT_DAILY_ROOT) -> list[dict[str, Any]]:
    latest_path = daily_root / "latest.json"
    if not latest_path.exists():
        return []
    payload = read_json(latest_path)
    return _trends_from_daily_files([latest_path]) if isinstance(payload, dict) else []


def build_google_trends_exports(
    *,
    daily_root: Path = DEFAULT_DAILY_ROOT,
    exports_root: Path = DEFAULT_EXPORTS_ROOT,
) -> tuple[Path, Path, list[dict[str, Any]]]:
    trends = latest_daily_trends(daily_root)
    exports_root.mkdir(parents=True, exist_ok=True)
    csv_path = exports_root / "latest_global.csv"
    jsonl_path = exports_root / "latest_global_ai.jsonl"
    fields = [
        "id",
        "region",
        "keyword",
        "normalized_keyword",
        "search_volume",
        "score",
        "started_at_unix",
        "ended_at_unix",
        "category_ids",
        "related_queries",
        "captured_at",
    ]
    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for trend in trends:
            row = ai_ready_trend(trend)
            writer.writerow({key: json.dumps(row[key], ensure_ascii=False) if isinstance(row[key], list) else row[key] for key in fields})

    with jsonl_path.open("w", encoding="utf-8") as handle:
        for trend in trends:
            handle.write(json.dumps(ai_ready_trend(trend), ensure_ascii=False) + "\n")
    return csv_path, jsonl_path, trends


def ai_ready_trend(trend: dict[str, Any]) -> dict[str, Any]:
    region = str(trend.get("region") or "").upper()
    keyword = str(trend.get("keyword") or "")
    normalized = str(trend.get("normalized_keyword") or re.sub(r"\s+", " ", keyword).strip().lower())
    trend_id = f"{region}:{normalized}"
    return {
        "id": trend_id,
        "region": region,
        "keyword": keyword,
        "normalized_keyword": normalized,
        "search_volume": trend.get("search_volume"),
        "score": trend.get("score"),
        "started_at_unix": trend.get("started_at_unix"),
        "ended_at_unix": trend.get("ended_at_unix"),
        "category_ids": trend.get("category_ids") or [],
        "related_queries": trend.get("related_queries") or [],
        "captured_at": trend.get("captured_at"),
    }


def build_google_trends_index(
    *,
    normalized_root: Path = DEFAULT_NORMALIZED_ROOT,
    daily_root: Path = DEFAULT_DAILY_ROOT,
    weekly_root: Path = DEFAULT_WEEKLY_ROOT,
    monthly_root: Path = DEFAULT_MONTHLY_ROOT,
    exports_root: Path = DEFAULT_EXPORTS_ROOT,
    indexes_root: Path = DEFAULT_INDEXES_ROOT,
) -> tuple[Path, dict[str, Any]]:
    region_latest = {
        path.parent.name.upper(): str(path).replace("\\", "/")
        for path in iter_region_latest_files(normalized_root)
    }
    payload = {
        "generated_at": iso_now(),
        "daily_latest": str((daily_root / "latest.json")).replace("\\", "/"),
        "weekly_latest": str((weekly_root / "latest.json")).replace("\\", "/"),
        "monthly_latest": str((monthly_root / "latest.json")).replace("\\", "/"),
        "region_latest_files": region_latest,
        "csv_export": str((exports_root / "latest_global.csv")).replace("\\", "/"),
        "ai_jsonl_export": str((exports_root / "latest_global_ai.jsonl")).replace("\\", "/"),
    }
    return write_json(indexes_root / "latest_global.json", payload), payload


def build_google_trends_all(
    *,
    build_date: date | None = None,
    normalized_root: Path = DEFAULT_NORMALIZED_ROOT,
    daily_root: Path = DEFAULT_DAILY_ROOT,
    weekly_root: Path = DEFAULT_WEEKLY_ROOT,
    monthly_root: Path = DEFAULT_MONTHLY_ROOT,
    exports_root: Path = DEFAULT_EXPORTS_ROOT,
    indexes_root: Path = DEFAULT_INDEXES_ROOT,
) -> PipelineBuildResult:
    daily_path, daily_payload = build_google_trends_daily(
        build_date=build_date,
        normalized_root=normalized_root,
        daily_root=daily_root,
    )
    weekly_path, _ = build_google_trends_weekly(
        build_date=build_date,
        daily_root=daily_root,
        weekly_root=weekly_root,
    )
    monthly_path, _ = build_google_trends_monthly(
        build_date=build_date,
        daily_root=daily_root,
        monthly_root=monthly_root,
    )
    csv_path, jsonl_path, trends = build_google_trends_exports(
        daily_root=daily_root,
        exports_root=exports_root,
    )
    index_path, _ = build_google_trends_index(
        normalized_root=normalized_root,
        daily_root=daily_root,
        weekly_root=weekly_root,
        monthly_root=monthly_root,
        exports_root=exports_root,
        indexes_root=indexes_root,
    )
    return PipelineBuildResult(
        daily_path=daily_path,
        weekly_path=weekly_path,
        monthly_path=monthly_path,
        csv_path=csv_path,
        jsonl_path=jsonl_path,
        index_path=index_path,
        total_trends=len(trends) or int(daily_payload.get("total_trends", 0)),
    )
