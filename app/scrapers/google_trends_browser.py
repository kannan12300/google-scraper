from __future__ import annotations

import asyncio
import json
import os
import random
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.agents.base_browser_agent import BaseBrowserAgent, BrowserRecoveryResult
from app.agents.browser_use_agent import BrowserUseRecoveryAgent


GOOGLE_TRENDS_SOURCE = "google_trends_browser"
DEFAULT_CAPTURE_ROOT = Path("data/google_trends_captured")
DEFAULT_USER_DATA_DIR = Path("data/google_trends_browser_profile")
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
    "batchexecute",
    "i0OFE",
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
KEYWORD_KEYS = ("keyword", "query", "title", "name")
START_KEYS = ("started_at_unix", "startTime", "startedAt", "startTimeUnix", "started")
END_KEYS = ("ended_at_unix", "endTime", "endedAt", "endTimeUnix", "ended")
SEARCH_VOLUME_KEYS = ("search_volume", "searchVolume", "formattedTraffic", "traffic")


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
    i0ofe_payload_found: bool
    page_failed_to_load: bool
    recovery_attempted: bool
    recovery_actions: list[str]
    errors: list[str]


@dataclass(frozen=True)
class AgentSettings:
    mode: str = "none"
    enabled: bool = False


@dataclass
class CaptureState:
    total_responses_seen: int = 0
    page_failed_to_load: bool = False
    captured_responses: list[CapturedResponse] = field(default_factory=list)
    useful_payloads: list[tuple[CapturedResponse, str]] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def utc_timestamp() -> str:
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")


def iso_now() -> str:
    return datetime.now(UTC).isoformat()


def parse_bool_env(value: str | None, default: bool) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "y", "on"}


def resolve_agent_settings(agent_mode: str | None = None) -> AgentSettings:
    env_mode = os.getenv("GOOGLE_TRENDS_AGENT_MODE", "none").strip().lower()
    requested_mode = (agent_mode or env_mode or "none").strip().lower()
    if requested_mode not in {"none", "browser_use"}:
        requested_mode = "none"

    env_enabled = parse_bool_env(os.getenv("GOOGLE_TRENDS_AGENT_ENABLED"), default=False)
    enabled = requested_mode != "none" and (env_enabled or agent_mode is not None)
    return AgentSettings(mode=requested_mode, enabled=enabled)


def is_useful_google_trends_response(text: str) -> bool:
    lowered = text.lower()
    return any(marker.lower() in lowered for marker in USEFUL_MARKERS)


def has_i0ofe_payload(text: str) -> bool:
    return "i0ofe" in text.lower()


def captured_i0ofe_payload_found(useful_payloads: list[tuple[CapturedResponse, str]]) -> bool:
    return any(has_i0ofe_payload(body) for _, body in useful_payloads)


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


def _json_loads_best_effort(text: str) -> Any:
    return json.loads(strip_xssi_prefix(text))


def _json_loads_first_value(text: str) -> Any:
    value, _ = json.JSONDecoder().raw_decode(text.strip())
    return value


def strip_google_batchexecute_metadata(text: str) -> str:
    cleaned = strip_xssi_prefix(text).strip()
    lines = [line for line in cleaned.splitlines() if line.strip()]
    if lines and lines[0].strip().isdigit():
        lines = lines[1:]
    return "\n".join(lines).strip()


def _walk_values(value: Any) -> list[Any]:
    values: list[Any] = []
    seen: set[int] = set()

    def walk(item: Any) -> None:
        if isinstance(item, (dict, list)):
            item_id = id(item)
            if item_id in seen:
                return
            seen.add(item_id)
        values.append(item)
        if isinstance(item, dict):
            for child in item.values():
                walk(child)
        elif isinstance(item, list):
            for child in item:
                walk(child)

    walk(value)
    return values


def _extract_json_string_payloads(value: Any) -> list[Any]:
    payloads: list[Any] = []
    for item in _walk_values(value):
        if not isinstance(item, str):
            continue
        candidate = item.strip()
        if not candidate or not any(marker.lower() in candidate.lower() for marker in USEFUL_MARKERS):
            continue
        if not (candidate.startswith("{") or candidate.startswith("[")):
            continue
        try:
            payloads.append(json.loads(candidate))
        except Exception:
            continue
    return payloads


def _candidate_json_fragments(text: str) -> list[str]:
    cleaned = strip_xssi_prefix(text).strip()
    fragments = [cleaned]
    for match in re.finditer(r"(\{.*?\}|\[.*?\])", cleaned, flags=re.DOTALL):
        fragment = match.group(1)
        if "i0OFE" in fragment or "trend" in fragment.lower():
            fragments.append(fragment)
    return fragments[:25]


def _first_present(value: dict[str, Any], keys: tuple[str, ...]) -> Any:
    for key in keys:
        if key in value:
            return value[key]
    lower_map = {str(key).lower(): item for key, item in value.items()}
    for key in keys:
        if key.lower() in lower_map:
            return lower_map[key.lower()]
    return None


def _text_from_value(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value.strip() or None
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, dict):
        for key in ("query", "keyword", "title", "name", "text"):
            text = _text_from_value(value.get(key))
            if text:
                return text
    return None


def _int_from_value(value: Any) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    if isinstance(value, str):
        digits = re.sub(r"[^\d]", "", value)
        return int(digits) if digits else None
    return None


def _list_texts(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value] if value else []
    if isinstance(value, dict):
        text = _text_from_value(value)
        return [text] if text else []
    if isinstance(value, list):
        texts: list[str] = []
        for item in value:
            texts.extend(_list_texts(item))
        return texts
    return []


def _category_ids(value: Any) -> list[int]:
    if value is None:
        return []
    if isinstance(value, dict):
        values = value.get("categoryIds") or value.get("category_ids") or value.get("ids") or value.get("id")
        return _category_ids(values)
    if isinstance(value, list):
        ids: list[int] = []
        for item in value:
            parsed = _int_from_value(item)
            if parsed is not None:
                ids.append(parsed)
        return ids
    parsed = _int_from_value(value)
    return [parsed] if parsed is not None else []


def _timestamp_from_row_value(value: Any) -> int | None:
    if isinstance(value, list) and value:
        return _int_from_value(value[0])
    return _int_from_value(value)


def _entities_from_i0ofe_row(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return _entities(value)

    entities: list[dict[str, Any]] = []
    for item in value:
        if isinstance(item, list):
            entity: dict[str, Any] = {}
            if len(item) > 0:
                entity["id"] = item[0]
            if len(item) > 1:
                entity["language"] = item[1]
            if len(item) > 2:
                entity["region"] = item[2]
            if entity:
                entities.append(entity)
        elif isinstance(item, dict):
            entities.extend(_entities(item))
    return entities


def _entities(value: Any) -> list[dict[str, Any]]:
    if value is None:
        return []
    if isinstance(value, dict):
        entity = {
            key: item
            for key, item in value.items()
            if key in {"id", "mid", "name", "title", "type", "description"}
        }
        if entity:
            return [entity]
        return []
    if isinstance(value, list):
        entities: list[dict[str, Any]] = []
        for item in value:
            entities.extend(_entities(item))
        return entities
    return []


def _looks_like_i0ofe_trend_row(row: Any) -> bool:
    if not isinstance(row, list) or len(row) < 13:
        return False
    return (
        isinstance(row[0], str)
        and isinstance(row[2], str)
        and isinstance(row[3], list)
        and (row[4] is None or isinstance(row[4], list))
    )


def normalize_i0ofe_trend_row(
    row: list[Any],
    *,
    fallback_region: str,
    captured_at: str,
) -> dict[str, Any] | None:
    if not _looks_like_i0ofe_trend_row(row):
        return None

    keyword = _text_from_value(row[0])
    if not keyword:
        return None

    normalized_keyword = _text_from_value(row[12]) or re.sub(r"\s+", " ", keyword).strip().lower()
    return {
        "keyword": keyword,
        "region": _text_from_value(row[2]) or fallback_region,
        "started_at_unix": _timestamp_from_row_value(row[3]),
        "ended_at_unix": _timestamp_from_row_value(row[4]),
        "search_volume": _int_from_value(row[6]),
        "score": _int_from_value(row[8]),
        "related_queries": _list_texts(row[9]),
        "category_ids": _category_ids(row[10]),
        "entities": _entities_from_i0ofe_row(row[11]),
        "normalized_keyword": re.sub(r"\s+", " ", normalized_keyword).strip().lower(),
        "captured_at": captured_at,
    }


def _find_i0ofe_rpc_payloads(outer: Any) -> list[Any]:
    payloads: list[Any] = []
    for value in _walk_values(outer):
        if not isinstance(value, list) or len(value) < 3:
            continue
        if value[0] == "wrb.fr" and value[1] == "i0OFE" and isinstance(value[2], str):
            try:
                payloads.append(json.loads(value[2]))
            except Exception:
                continue
    return payloads


def _parse_wrb_i0ofe_trends(
    text: str,
    *,
    region: str,
    captured_at: str,
) -> list[dict[str, Any]]:
    try:
        outer = _json_loads_first_value(strip_google_batchexecute_metadata(text))
    except Exception:
        return []

    trends: list[dict[str, Any]] = []
    seen_keywords: set[str] = set()
    for payload in _find_i0ofe_rpc_payloads(outer):
        for value in _walk_values(payload):
            if not _looks_like_i0ofe_trend_row(value):
                continue
            normalized = normalize_i0ofe_trend_row(
                value,
                fallback_region=region,
                captured_at=captured_at,
            )
            if normalized is None:
                continue
            dedupe_key = normalized["normalized_keyword"]
            if dedupe_key in seen_keywords:
                continue
            seen_keywords.add(dedupe_key)
            trends.append(normalized)
    return trends


def normalize_google_trends_candidate(
    candidate: dict[str, Any],
    *,
    region: str,
    captured_at: str,
) -> dict[str, Any] | None:
    keyword = _text_from_value(_first_present(candidate, KEYWORD_KEYS))
    if not keyword:
        return None

    has_trend_evidence = any(
        _first_present(candidate, keys) is not None
        for keys in (START_KEYS, END_KEYS, SEARCH_VOLUME_KEYS)
    ) or any(
        key in candidate
        for key in (
            "score",
            "related_queries",
            "relatedQueries",
            "relatedSearches",
            "category_ids",
            "categoryIds",
            "categories",
            "category",
            "entities",
            "entity",
        )
    )
    if not has_trend_evidence:
        return None

    related_value = (
        candidate.get("related_queries")
        or candidate.get("relatedQueries")
        or candidate.get("queries")
        or candidate.get("relatedSearches")
    )
    category_value = (
        candidate.get("category_ids")
        or candidate.get("categoryIds")
        or candidate.get("categories")
        or candidate.get("category")
    )
    entity_value = candidate.get("entities") or candidate.get("entity")

    return {
        "keyword": keyword,
        "region": region,
        "started_at_unix": _int_from_value(_first_present(candidate, START_KEYS)),
        "ended_at_unix": _int_from_value(_first_present(candidate, END_KEYS)),
        "search_volume": _text_from_value(_first_present(candidate, SEARCH_VOLUME_KEYS)),
        "score": _int_from_value(candidate.get("score")),
        "related_queries": _list_texts(related_value),
        "category_ids": _category_ids(category_value),
        "entities": _entities(entity_value),
        "normalized_keyword": re.sub(r"\s+", " ", keyword).strip().lower(),
        "captured_at": captured_at,
    }


def parse_i0ofe_trends_from_text(
    text: str,
    *,
    region: str,
    captured_at: str | None = None,
) -> list[dict[str, Any]]:
    captured_at = captured_at or iso_now()
    wrb_trends = _parse_wrb_i0ofe_trends(text, region=region, captured_at=captured_at)
    if wrb_trends:
        return wrb_trends

    parsed_roots: list[Any] = []
    for fragment in _candidate_json_fragments(text):
        try:
            root = _json_loads_best_effort(fragment)
        except Exception:
            continue
        parsed_roots.append(root)
        parsed_roots.extend(_extract_json_string_payloads(root))

    trends: list[dict[str, Any]] = []
    seen_keywords: set[str] = set()
    for root in parsed_roots:
        for value in _walk_values(root):
            if not isinstance(value, dict) or not _looks_like_trend_object(value):
                continue
            normalized = normalize_google_trends_candidate(
                value,
                region=region,
                captured_at=captured_at,
            )
            if normalized is None:
                continue
            dedupe_key = normalized["normalized_keyword"]
            if dedupe_key in seen_keywords:
                continue
            seen_keywords.add(dedupe_key)
            trends.append(normalized)
    return trends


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
    i0ofe_payload_found: bool = False,
    page_failed_to_load: bool = False,
    agent_mode: str = "none",
    recovery_attempted: bool = False,
    recovery_actions: list[str] | None = None,
) -> Path:
    capture_dir.mkdir(parents=True, exist_ok=True)
    manifest = {
        "region": region,
        "page_url": page_url,
        "started_at": started_at,
        "finished_at": finished_at,
        "total_responses_seen": total_responses_seen,
        "useful_responses_saved": useful_responses_saved,
        "i0ofe_payload_found": i0ofe_payload_found,
        "page_failed_to_load": page_failed_to_load,
        "agent_mode": agent_mode,
        "recovery_attempted": recovery_attempted,
        "recovery_actions": recovery_actions or [],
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


class HybridGoogleTrendsCollector:
    def __init__(
        self,
        *,
        region: str = "IN",
        capture_root: Path = DEFAULT_CAPTURE_ROOT,
        agent_mode: str | None = None,
        agent: BaseBrowserAgent | None = None,
    ) -> None:
        self.region = region.strip().upper() or "IN"
        self.page_url = PAGE_URL_TEMPLATE.format(region=self.region)
        self.capture_dir = build_capture_dir(self.region, capture_root)
        self.agent_settings = resolve_agent_settings(agent_mode)
        self.agent = agent or self._build_agent()

    def _build_agent(self) -> BaseBrowserAgent | None:
        if self.agent_settings.enabled and self.agent_settings.mode == "browser_use":
            return BrowserUseRecoveryAgent()
        return None

    async def collect(self) -> GoogleTrendsBrowserResult:
        from playwright.async_api import async_playwright

        started_at = iso_now()
        state = CaptureState()
        response_tasks: set[asyncio.Task[None]] = set()
        recovery_result = BrowserRecoveryResult(
            attempted=False,
            recovered=False,
            reason="not_requested",
        )
        browser = None
        context = None

        def log(message: str) -> None:
            state.errors.append(message)

        async def handle_response(response: Any) -> None:
            state.total_responses_seen += 1

            url = getattr(response, "url", "")
            if "trends.google.com" not in url:
                return

            status = getattr(response, "status", None)
            content_type = None
            try:
                content_type = response.headers.get("content-type")
            except Exception as exc:
                state.errors.append(f"[PLAYWRIGHT_CAPTURE] Could not read response headers for {url}: {exc}")

            body = ""
            body_error = None
            try:
                body = await asyncio.wait_for(response.text(), timeout=10)
            except Exception as exc:
                body_error = str(exc)
                state.errors.append(f"[PLAYWRIGHT_CAPTURE] Could not read response body for {url}: {exc}")

            filename = None
            if body and is_useful_google_trends_response(body):
                filename = f"response_{len(state.useful_payloads) + 1:03d}.txt"
                try:
                    (self.capture_dir / filename).write_text(body, encoding="utf-8")
                except Exception as exc:
                    state.errors.append(f"[PLAYWRIGHT_CAPTURE] Could not save {filename} for {url}: {exc}")
                    filename = None
                else:
                    captured = CapturedResponse(
                        url=url,
                        status=status,
                        content_type=content_type,
                        filename=filename,
                        error=body_error,
                    )
                    state.captured_responses.append(captured)
                    state.useful_payloads.append((captured, body))
                    return

            state.captured_responses.append(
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
            self.capture_dir.mkdir(parents=True, exist_ok=True)
            async with async_playwright() as playwright:
                headless = parse_bool_env(os.getenv("GOOGLE_TRENDS_HEADLESS"), default=False)
                use_persistent_context = parse_bool_env(
                    os.getenv("GOOGLE_TRENDS_PERSISTENT_CONTEXT"),
                    default=False,
                )

                if use_persistent_context:
                    context = await playwright.chromium.launch_persistent_context(
                        user_data_dir=str(DEFAULT_USER_DATA_DIR),
                        headless=headless,
                        user_agent=REALISTIC_USER_AGENT,
                        viewport=self._random_viewport(),
                        locale="en-US",
                        timezone_id="Asia/Kolkata",
                        timeout=30_000,
                    )
                else:
                    browser = await playwright.chromium.launch(headless=headless, timeout=30_000)
                    context = await browser.new_context(
                        user_agent=REALISTIC_USER_AGENT,
                        viewport=self._random_viewport(),
                        locale="en-US",
                        timezone_id="Asia/Kolkata",
                        storage_state=self._storage_state_path(),
                    )

                page = await context.new_page()
                page.set_default_timeout(30_000)
                page.on("response", response_listener)

                await self._run_primary_capture(page, state)
                await self._drain_responses(response_tasks)

                recovery_reason = self._recovery_reason(state)
                if recovery_reason:
                    if self.agent is not None:
                        recovery_result = await self.agent.recover(
                            page=page,
                            page_url=self.page_url,
                            reason=recovery_reason,
                        )
                        state.errors.extend(recovery_result.actions)
                        state.errors.extend(recovery_result.errors)
                        await self._wait_after_recovery(page, state)
                        await self._drain_responses(response_tasks)
                    else:
                        log(f"[RECOVERY_MODE] skipped; agent disabled; reason={recovery_reason}")
        except Exception as exc:
            state.errors.append(f"[PLAYWRIGHT_CAPTURE] Browser capture failed: {exc}")
        finally:
            await self._drain_responses(response_tasks)
            if context is not None:
                try:
                    await context.close()
                except Exception as exc:
                    state.errors.append(f"[PLAYWRIGHT_CAPTURE] Context close failed: {exc}")
            if browser is not None:
                try:
                    await browser.close()
                except Exception as exc:
                    state.errors.append(f"[PLAYWRIGHT_CAPTURE] Browser close failed: {exc}")

        parser_extracted_count = 0
        for _, body in state.useful_payloads:
            parser_extracted_count += len(parse_captured_google_trends_payload(body))
        state.errors.append(f"[PARSER] extracted_count={parser_extracted_count}")

        i0ofe_payload_found = captured_i0ofe_payload_found(state.useful_payloads)
        status = "success" if state.useful_payloads else "failed"
        await _save_to_database_if_available(
            region=self.region,
            status=status,
            useful_payloads=state.useful_payloads,
            errors=state.errors,
        )

        recovery_actions = recovery_result.actions + recovery_result.errors
        write_manifest(
            capture_dir=self.capture_dir,
            region=self.region,
            page_url=self.page_url,
            started_at=started_at,
            finished_at=iso_now(),
            total_responses_seen=state.total_responses_seen,
            useful_responses_saved=len(state.useful_payloads),
            captured_responses=state.captured_responses,
            errors=state.errors,
            i0ofe_payload_found=i0ofe_payload_found,
            page_failed_to_load=state.page_failed_to_load,
            agent_mode=self.agent_settings.mode if self.agent_settings.enabled else "none",
            recovery_attempted=recovery_result.attempted,
            recovery_actions=recovery_actions,
        )

        return GoogleTrendsBrowserResult(
            region=self.region,
            page_url=self.page_url,
            capture_dir=self.capture_dir,
            total_responses_seen=state.total_responses_seen,
            useful_responses_saved=len(state.useful_payloads),
            useful_response_urls=[captured.url for captured, _ in state.useful_payloads],
            parser_extracted_count=parser_extracted_count,
            i0ofe_payload_found=i0ofe_payload_found,
            page_failed_to_load=state.page_failed_to_load,
            recovery_attempted=recovery_result.attempted,
            recovery_actions=recovery_actions,
            errors=state.errors,
        )

    async def _run_primary_capture(self, page: Any, state: CaptureState) -> None:
        state.errors.append(f"[PLAYWRIGHT_CAPTURE] opening {self.page_url}")
        try:
            await page.goto(self.page_url, wait_until="load", timeout=60_000)
        except Exception as exc:
            state.page_failed_to_load = True
            state.errors.append(f"[PLAYWRIGHT_CAPTURE] Page load error for {self.page_url}: {exc}")

        await self._random_wait(page, 12_000, 17_000)
        await self._random_scroll(page, state)
        await self._random_wait(page, 8_000, 12_000)

    async def _wait_after_recovery(self, page: Any, state: CaptureState) -> None:
        state.errors.append("[RECOVERY_MODE] returned control to Playwright capture")
        await self._random_wait(page, 8_000, 12_000)
        await self._random_scroll(page, state)
        await self._random_wait(page, 6_000, 10_000)

    async def _random_wait(self, page: Any, min_ms: int, max_ms: int) -> None:
        await page.wait_for_timeout(random.randint(min_ms, max_ms))

    async def _random_scroll(self, page: Any, state: CaptureState) -> None:
        for _ in range(random.randint(5, 8)):
            scroll_y = random.randint(280, 760)
            try:
                await page.mouse.wheel(0, scroll_y)
            except Exception as exc:
                state.errors.append(f"[PLAYWRIGHT_CAPTURE] Scroll error: {exc}")
                break
            await page.wait_for_timeout(random.randint(650, 1400))

    async def _drain_responses(self, response_tasks: set[asyncio.Task[None]]) -> None:
        if response_tasks:
            await asyncio.gather(*response_tasks, return_exceptions=True)

    def _recovery_reason(self, state: CaptureState) -> str | None:
        if state.useful_payloads == []:
            return "useful_responses_saved == 0"
        if not captured_i0ofe_payload_found(state.useful_payloads):
            return "no i0OFE payload found"
        if state.page_failed_to_load:
            return "Trends page failed to load"
        return None

    def _random_viewport(self) -> dict[str, int]:
        return {
            "width": random.choice([1280, 1366, 1440]),
            "height": random.choice([720, 768, 820, 900]),
        }

    def _storage_state_path(self) -> str | None:
        path = os.getenv("GOOGLE_TRENDS_STORAGE_STATE")
        if not path:
            return None
        candidate = Path(path)
        return str(candidate) if candidate.exists() else None


async def collect_google_trends_browser(
    *,
    region: str = "IN",
    capture_root: Path = DEFAULT_CAPTURE_ROOT,
    agent_mode: str | None = None,
) -> GoogleTrendsBrowserResult:
    collector = HybridGoogleTrendsCollector(
        region=region,
        capture_root=capture_root,
        agent_mode=agent_mode,
    )
    return await collector.collect()
