from __future__ import annotations

import json
import shutil
import asyncio
from pathlib import Path
from uuid import uuid4

from app.agents.base_browser_agent import BrowserRecoveryResult
from app.scrapers.google_trends_browser import (
    CapturedResponse,
    CaptureState,
    HybridGoogleTrendsCollector,
    captured_i0ofe_payload_found,
    is_useful_google_trends_response,
    parse_captured_google_trends_payload,
    resolve_agent_settings,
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
    assert is_useful_google_trends_response('["batchexecute","i0OFE"]')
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


def test_browser_use_fallback_activation_from_cli_agent() -> None:
    settings = resolve_agent_settings("browser_use")

    assert settings.enabled
    assert settings.mode == "browser_use"


def test_failed_normal_capture_triggers_recovery() -> None:
    collector = HybridGoogleTrendsCollector(region="IN", agent_mode="browser_use")
    state = CaptureState(page_failed_to_load=True)

    assert collector._recovery_reason(state) is not None


def test_no_i0ofe_payload_triggers_recovery() -> None:
    collector = HybridGoogleTrendsCollector(region="IN", agent_mode="browser_use")
    state = CaptureState(
        useful_payloads=[
            (
                CapturedResponse(
                    url="https://trends.google.com/_/TrendsUi/data/batchexecute",
                    status=200,
                    content_type="application/json",
                    filename="response_001.txt",
                ),
                '{"default": {"trending": true}}',
            )
        ]
    )

    assert not captured_i0ofe_payload_found(state.useful_payloads)
    assert collector._recovery_reason(state) == "no i0OFE payload found"


def test_recovery_does_not_break_parser() -> None:
    text = ")]}'\n{\"default\":{\"items\":[{\"query\":\"hybrid trend\",\"i0OFE\":true}]}}"

    assert parse_captured_google_trends_payload(text)


class FakePage:
    def __init__(self) -> None:
        self.actions: list[str] = []
        self.mouse = self

    async def wait_for_timeout(self, ms: int) -> None:
        self.actions.append(f"wait:{ms}")

    async def wheel(self, x: int, y: int) -> None:
        self.actions.append(f"wheel:{x}:{y}")


def test_recovery_returns_control_to_playwright_capture() -> None:
    async def run() -> None:
        collector = HybridGoogleTrendsCollector(region="IN", agent_mode="browser_use")
        page = FakePage()
        state = CaptureState()

        await collector._wait_after_recovery(page, state)

        assert "[RECOVERY_MODE] returned control to Playwright capture" in state.errors
        assert any(action.startswith("wheel:") for action in page.actions)

    asyncio.run(run())


class FakeRecoveryAgent:
    name = "browser_use"

    async def recover(self, *, page, page_url: str, reason: str) -> BrowserRecoveryResult:
        return BrowserRecoveryResult(
            attempted=True,
            recovered=True,
            reason=reason,
            actions=["[BROWSER_USE] fake recovery complete"],
        )
