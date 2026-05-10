from __future__ import annotations

import asyncio
import json
import os
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


GOOGLE_TRENDS_SOURCE = "google_trends_browser"
DEFAULT_CAPTURE_ROOT = Path("data/google_trends_captured")
PAGE_URL_TEMPLATE = "https://trends.google.com/trending?geo={region}"
REALISTIC_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36"
)
USEFUL_MARKERS = (
    ")]}'",
    "trending",
    "trend",
    "searchVolume",
    "queries",
    "entity",
    "rankedList",
    "default",
)
TREND_OBJECT_KEYS = {
    "title",
    "query",
    "queries",
    "trend",
    "trending",
    "searchVolume",
    "formattedTraffic",
    "entity",
    "rankedList",
    "articles",
}


@dataclass(frozen=True)
class CapturedResponse:
    url: str
    status: int | None
    content_type: str | None
    filename: str | None = None
    error: str | None = None


@dataclass(frozen=True)
class GoogleTrendsBrowserResult:
    region: str
    page_url: str
    capture_dir: Path
    total_responses_seen: int
    useful_responses_saved: int
    useful_response_urls: list[str]
    parser_extracted_count: int
    errors: list[str]


def utc_timestamp() -> str:
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")


def iso_now() -> str:
    return datetime.now(UTC).isoformat()


def parse_bool_env(value: str | None, default: bool) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "y", "on"}


def is_useful_google_trends_response(text: str) -> bool:
    lowered = text.lower()
    return any(marker.lower() in lowered for marker in USEFUL_MARKERS)


def strip_xssi_prefix(text: str) -> str:
    stripped = text.lstrip()
    if not stripped.startswith(")]}'"):
        return text

    remainder = stripped[4:]
    if remainder.startswith("\n"):
        return remainder[1:]
    if remainder.startswith("\r\n"):
        return remainder[2:]
    return remainder.lstrip()


def _looks_like_trend_object(value: dict[str, Any]) -> bool:
    normalized_keys = {str(key) for key in value.keys()}
    if normalized_keys & TREND_OBJECT_KEYS:
        return True

    for key, item in value.items():
        key_text = str(key).lower()
        if "trend" in key_text or key_text in {"query", "queries", "entity"}:
            return True
        if isinstance(item, str):
            item_text = item.lower()
            if "trend" in item_text or "searchvolume" in item_text:
                return True
    return False


def parse_captured_google_trends_payload(text: str) -> list[dict]:
    try:
        payload = json.loads(strip_xssi_prefix(text))
    except Exception:
        return []

    found: list[dict] = []
    seen: set[int] = set()

    def walk(value: Any) -> None:
        if isinstance(value, dict):
            value_id = id(value)
            if value_id in seen:
                return
            seen.add(value_id)

            if _looks_like_trend_object(value):
                found.append(value)

            for child in value.values():
                walk(child)
        elif isinstance(value, list):
            for child in value:
                walk(child)

    try:
        walk(payload)
    except Exception:
        return found

    return found


def build_capture_dir(region: str, capture_root: Path = DEFAULT_CAPTURE_ROOT) -> Path:
    clean_region = region.strip().upper() or "IN"
    return capture_root / clean_region / utc_timestamp()


def write_manifest(
    *,
    capture_dir: Path,
    region: str,
    page_url: str,
    started_at: str,
    finished_at: str,
    total_responses_seen: int,
    useful_responses_saved: int,
    captured_responses: list[CapturedResponse],
    errors: list[str],
) -> Path:
    capture_dir.mkdir(parents=True, exist_ok=True)
    manifest = {
        "region": region,
        "page_url": page_url,
        "started_at": started_at,
        "finished_at": finished_at,
        "total_responses_seen": total_responses_seen,
        "useful_responses_saved": useful_responses_saved,
        "captured_responses": [
            {
                "url": response.url,
                "status_code": response.status,
                "content_type": response.content_type,
                "filename": response.filename,
                "error": response.error,
            }
            for response in captured_responses
        ],
        "errors": errors,
    }
    manifest_path = capture_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    return manifest_path


async def _save_to_database_if_available(
    *,
    region: str,
    status: str,
    useful_payloads: list[tuple[CapturedResponse, str]],
    errors: list[str],
) -> None:
    try:
        from app.db import SessionLocal  # type: ignore
        from app.models import CollectionRun, RawPayload  # type: ignore
    except Exception:
        return

    try:
        session = SessionLocal()
    except Exception as exc:
        errors.append(f"DB session unavailable: {exc}")
        return

    try:
        run = CollectionRun(source=GOOGLE_TRENDS_SOURCE, status=status)
        session.add(run)
        session.flush()

        for captured, body in useful_payloads:
            raw_payload = RawPayload(
                collection_run_id=getattr(run, "id", None),
                source=GOOGLE_TRENDS_SOURCE,
                payload_type="browser_network_capture",
                source_url=captured.url,
                region=region,
                body=body,
            )
            session.add(raw_payload)

        session.commit()
    except Exception as exc:
        errors.append(f"DB save failed: {exc}")
        try:
            session.rollback()
        except Exception:
            pass
    finally:
        try:
            session.close()
        except Exception:
            pass


async def collect_google_trends_browser(
    *,
    region: str = "IN",
    capture_root: Path = DEFAULT_CAPTURE_ROOT,
) -> GoogleTrendsBrowserResult:
    from playwright.async_api import async_playwright

    normalized_region = region.strip().upper() or "IN"
    page_url = PAGE_URL_TEMPLATE.format(region=normalized_region)
    capture_dir = build_capture_dir(normalized_region, capture_root)
    started_at = iso_now()
    errors: list[str] = []
    captured_responses: list[CapturedResponse] = []
    useful_payloads: list[tuple[CapturedResponse, str]] = []
    response_tasks: set[asyncio.Task[None]] = set()
    total_responses_seen = 0

    browser = None
    context = None

    async def handle_response(response: Any) -> None:
        nonlocal total_responses_seen
        total_responses_seen += 1

        url = getattr(response, "url", "")
        if "trends.google.com" not in url:
            return

        status = getattr(response, "status", None)
        content_type = None
        try:
            content_type = response.headers.get("content-type")
        except Exception as exc:
            errors.append(f"Could not read response headers for {url}: {exc}")

        body = ""
        body_error = None
        try:
            body = await asyncio.wait_for(response.text(), timeout=10)
        except Exception as exc:
            body_error = str(exc)
            errors.append(f"Could not read response body for {url}: {exc}")

        filename = None
        if body and is_useful_google_trends_response(body):
            filename = f"response_{len(useful_payloads) + 1:03d}.txt"
            try:
                (capture_dir / filename).write_text(body, encoding="utf-8")
            except Exception as exc:
                errors.append(f"Could not save {filename} for {url}: {exc}")
                filename = None
            else:
                captured = CapturedResponse(
                    url=url,
                    status=status,
                    content_type=content_type,
                    filename=filename,
                    error=body_error,
                )
                captured_responses.append(captured)
                useful_payloads.append((captured, body))
                return

        captured_responses.append(
            CapturedResponse(
                url=url,
                status=status,
                content_type=content_type,
                filename=filename,
                error=body_error,
            )
        )

    def response_listener(response: Any) -> None:
        task = asyncio.create_task(handle_response(response))
        response_tasks.add(task)
        task.add_done_callback(response_tasks.discard)

    try:
        capture_dir.mkdir(parents=True, exist_ok=True)
        async with async_playwright() as playwright:
            headless = parse_bool_env(os.getenv("GOOGLE_TRENDS_HEADLESS"), default=False)
            browser = await playwright.chromium.launch(headless=headless, timeout=30_000)
            context = await browser.new_context(
                user_agent=REALISTIC_USER_AGENT,
                viewport={"width": 1366, "height": 768},
                locale="en-US",
                timezone_id="Asia/Kolkata",
            )
            page = await context.new_page()
            page.set_default_timeout(30_000)
            page.on("response", response_listener)

            try:
                await page.goto(page_url, wait_until="load", timeout=60_000)
            except Exception as exc:
                errors.append(f"Page load error for {page_url}: {exc}")

            await page.wait_for_timeout(15_000)
            for scroll_y in (350, 700, 1050, 1400, 1800, 2200):
                try:
                    await page.mouse.wheel(0, scroll_y)
                except Exception as exc:
                    errors.append(f"Scroll error: {exc}")
                    break
                await page.wait_for_timeout(900)
            await page.wait_for_timeout(10_000)
            if response_tasks:
                await asyncio.gather(*response_tasks, return_exceptions=True)
    except Exception as exc:
        errors.append(f"Browser capture failed: {exc}")
    finally:
        if response_tasks:
            await asyncio.gather(*response_tasks, return_exceptions=True)
        if context is not None:
            try:
                await context.close()
            except Exception as exc:
                errors.append(f"Context close failed: {exc}")
        if browser is not None:
            try:
                await browser.close()
            except Exception as exc:
                errors.append(f"Browser close failed: {exc}")

    parser_extracted_count = 0
    for _, body in useful_payloads:
        parser_extracted_count += len(parse_captured_google_trends_payload(body))

    status = "success" if useful_payloads else "failed"
    await _save_to_database_if_available(
        region=normalized_region,
        status=status,
        useful_payloads=useful_payloads,
        errors=errors,
    )

    write_manifest(
        capture_dir=capture_dir,
        region=normalized_region,
        page_url=page_url,
        started_at=started_at,
        finished_at=iso_now(),
        total_responses_seen=total_responses_seen,
        useful_responses_saved=len(useful_payloads),
        captured_responses=captured_responses,
        errors=errors,
    )

    return GoogleTrendsBrowserResult(
        region=normalized_region,
        page_url=page_url,
        capture_dir=capture_dir,
        total_responses_seen=total_responses_seen,
        useful_responses_saved=len(useful_payloads),
        useful_response_urls=[captured.url for captured, _ in useful_payloads],
        parser_extracted_count=parser_extracted_count,
        errors=errors,
    )
