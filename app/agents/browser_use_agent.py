from __future__ import annotations

import asyncio
import random
from dataclasses import dataclass
from typing import Any

from app.agents.base_browser_agent import BrowserRecoveryResult


CONSENT_SELECTORS = (
    "button:has-text('Accept all')",
    "button:has-text('I agree')",
    "button:has-text('Accept')",
    "button:has-text('Agree')",
    "text=Accept all",
    "text=I agree",
)


@dataclass
class BrowserUseRecoveryAgent:
    """Small Browser Use augmentation layer for page recovery.

    This class intentionally keeps trend extraction in Playwright network
    interception. Browser Use is optional and never used for visual parsing.
    When no Browser Use runtime is configured, the same recovery contract is
    satisfied with deterministic Playwright interactions.
    """

    name: str = "browser_use"
    min_wait_ms: int = 800
    max_wait_ms: int = 2200

    def __post_init__(self) -> None:
        self.browser_use_available = self._browser_use_available()

    @staticmethod
    def _browser_use_available() -> bool:
        try:
            import browser_use  # noqa: F401
        except Exception:
            return False
        return True

    async def recover(self, *, page: Any, page_url: str, reason: str) -> BrowserRecoveryResult:
        actions: list[str] = []
        errors: list[str] = []
        actions.append("[BROWSER_USE] recovery layer activated")
        actions.append(f"[RECOVERY_MODE] reason={reason}")
        if self.browser_use_available:
            actions.append("[BROWSER_USE] package available; using non-visual recovery contract")
        else:
            actions.append("[BROWSER_USE] package unavailable; using Playwright-compatible recovery contract")

        try:
            await page.goto(page_url, wait_until="domcontentloaded", timeout=60_000)
            actions.append("[RECOVERY_MODE] reopened Trends page")
        except Exception as exc:
            errors.append(f"[BROWSER_USE] reopen failed: {exc}")

        await self._wait_human(actions)
        await self._accept_consent_if_present(page, actions, errors)
        await self._natural_scroll(page, actions, errors)

        try:
            await page.reload(wait_until="domcontentloaded", timeout=60_000)
            actions.append("[RECOVERY_MODE] reloaded page after interaction")
        except Exception as exc:
            errors.append(f"[BROWSER_USE] reload failed: {exc}")

        await self._wait_human(actions)
        await self._natural_scroll(page, actions, errors)
        return BrowserRecoveryResult(
            attempted=True,
            recovered=not errors,
            reason=reason,
            actions=actions,
            errors=errors,
        )

    async def _wait_human(self, actions: list[str]) -> None:
        wait_ms = random.randint(self.min_wait_ms, self.max_wait_ms)
        await asyncio.sleep(wait_ms / 1000)
        actions.append(f"[BROWSER_USE] waited {wait_ms}ms")

    async def _accept_consent_if_present(self, page: Any, actions: list[str], errors: list[str]) -> None:
        for selector in CONSENT_SELECTORS:
            try:
                locator = page.locator(selector).first
                if await locator.count() == 0:
                    continue
                if not await locator.is_visible(timeout=1_000):
                    continue
                await locator.click(timeout=3_000)
                actions.append(f"[BROWSER_USE] accepted consent with selector={selector}")
                await self._wait_human(actions)
                return
            except Exception as exc:
                errors.append(f"[BROWSER_USE] consent selector failed ({selector}): {exc}")

    async def _natural_scroll(self, page: Any, actions: list[str], errors: list[str]) -> None:
        for _ in range(random.randint(4, 7)):
            delta_y = random.randint(260, 760)
            try:
                await page.mouse.wheel(0, delta_y)
                actions.append(f"[BROWSER_USE] scrolled {delta_y}px")
            except Exception as exc:
                errors.append(f"[BROWSER_USE] scroll failed: {exc}")
                return
            await self._wait_human(actions)

        try:
            await page.keyboard.press("Home")
            actions.append("[BROWSER_USE] returned near top with keyboard")
        except Exception as exc:
            errors.append(f"[BROWSER_USE] keyboard interaction failed: {exc}")
