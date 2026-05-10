from __future__ import annotations

import asyncio
import json
import random
from dataclasses import dataclass, field
from pathlib import Path
from typing import Awaitable, Callable

from app.scrapers.google_trends_browser import (
    DEFAULT_CAPTURE_ROOT,
    GoogleTrendsBrowserResult,
    collect_google_trends_browser,
    iso_now,
    parse_i0ofe_trends_from_text,
)


GLOBAL_GOOGLE_TRENDS_REGIONS = [
    "AR",
    "AU",
    "AT",
    "BE",
    "BD",
    "BR",
    "CA",
    "CH",
    "CL",
    "CO",
    "CZ",
    "DE",
    "DK",
    "EG",
    "ES",
    "FI",
    "FR",
    "GB",
    "GR",
    "HK",
    "HU",
    "ID",
    "IE",
    "IL",
    "IN",
    "IT",
    "JP",
    "KE",
    "KR",
    "MY",
    "MX",
    "NG",
    "NL",
    "NO",
    "NZ",
    "PH",
    "PK",
    "PL",
    "PT",
    "RO",
    "RU",
    "SA",
    "SE",
    "SG",
    "TH",
    "TR",
    "TW",
    "UA",
    "US",
    "VN",
    "ZA",
    "AE",
]
DEFAULT_NORMALIZED_ROOT = Path("data/google_trends_normalized")


@dataclass(frozen=True)
class GlobalRegionResult:
    region: str
    success: bool
    capture_dir: Path | None
    normalized_path: Path | None
    normalized_count: int
    useful_responses_saved: int = 0
    i0ofe_payload_found: bool = False
    errors: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class GlobalGoogleTrendsResult:
    regions_requested: list[str]
    regions_completed: int
    regions_failed: int
    results: list[GlobalRegionResult]


CollectorFactory = Callable[[str], Awaitable[GoogleTrendsBrowserResult]]


def parse_regions_arg(regions: str | None) -> list[str]:
    if not regions:
        return GLOBAL_GOOGLE_TRENDS_REGIONS.copy()
    parsed = [region.strip().upper() for region in regions.split(",") if region.strip()]
    return parsed or GLOBAL_GOOGLE_TRENDS_REGIONS.copy()


def apply_region_limit(regions: list[str], limit: int | None) -> list[str]:
    if limit is None or limit <= 0:
        return regions
    return regions[:limit]


def _iter_response_files(capture_dir: Path) -> list[Path]:
    return sorted(capture_dir.glob("response_*.txt"))


def normalize_capture_dir(
    *,
    region: str,
    capture_dir: Path,
    normalized_root: Path = DEFAULT_NORMALIZED_ROOT,
) -> tuple[Path, list[dict]]:
    captured_at = iso_now()
    trends: list[dict] = []
    seen_keywords: set[str] = set()

    for response_file in _iter_response_files(capture_dir):
        try:
            text = response_file.read_text(encoding="utf-8")
        except Exception:
            continue
        for trend in parse_i0ofe_trends_from_text(text, region=region, captured_at=captured_at):
            dedupe_key = trend.get("normalized_keyword")
            if dedupe_key in seen_keywords:
                continue
            if dedupe_key:
                seen_keywords.add(dedupe_key)
            trends.append(trend)

    normalized_dir = normalized_root / region
    normalized_dir.mkdir(parents=True, exist_ok=True)
    timestamp = capture_dir.name
    timestamped_path = normalized_dir / f"{timestamp}.json"
    latest_path = normalized_dir / "latest.json"
    payload = json.dumps(trends, indent=2, ensure_ascii=False)
    timestamped_path.write_text(payload, encoding="utf-8")
    latest_path.write_text(payload, encoding="utf-8")
    return latest_path, trends


async def collect_google_trends_global(
    *,
    regions: list[str] | None = None,
    limit: int | None = None,
    agent_mode: str | None = None,
    concurrency: int = 1,
    delay_range_seconds: tuple[int, int] = (8, 20),
    capture_root: Path = DEFAULT_CAPTURE_ROOT,
    normalized_root: Path = DEFAULT_NORMALIZED_ROOT,
    collector_factory: CollectorFactory | None = None,
) -> GlobalGoogleTrendsResult:
    selected_regions = apply_region_limit(regions or GLOBAL_GOOGLE_TRENDS_REGIONS.copy(), limit)
    if concurrency != 1:
        raise ValueError("Global Google Trends collection currently supports concurrency=1 only.")

    async def default_factory(region: str) -> GoogleTrendsBrowserResult:
        return await collect_google_trends_browser(
            region=region,
            capture_root=capture_root,
            agent_mode=agent_mode,
        )

    run_collector = collector_factory or default_factory
    results: list[GlobalRegionResult] = []

    for index, region in enumerate(selected_regions):
        normalized_region = region.strip().upper()
        try:
            capture_result = await run_collector(normalized_region)
            normalized_path, trends = normalize_capture_dir(
                region=normalized_region,
                capture_dir=capture_result.capture_dir,
                normalized_root=normalized_root,
            )
            success = capture_result.useful_responses_saved > 0
            results.append(
                GlobalRegionResult(
                    region=normalized_region,
                    success=success,
                    capture_dir=capture_result.capture_dir,
                    normalized_path=normalized_path,
                    normalized_count=len(trends),
                    useful_responses_saved=capture_result.useful_responses_saved,
                    i0ofe_payload_found=capture_result.i0ofe_payload_found,
                    errors=capture_result.errors,
                )
            )
        except Exception as exc:
            results.append(
                GlobalRegionResult(
                    region=normalized_region,
                    success=False,
                    capture_dir=None,
                    normalized_path=None,
                    normalized_count=0,
                    errors=[str(exc)],
                )
            )

        if index < len(selected_regions) - 1:
            min_delay, max_delay = delay_range_seconds
            if max_delay > 0:
                await asyncio.sleep(random.randint(min_delay, max_delay))

    failed = sum(1 for result in results if not result.success)
    return GlobalGoogleTrendsResult(
        regions_requested=selected_regions,
        regions_completed=len(results) - failed,
        regions_failed=failed,
        results=results,
    )
