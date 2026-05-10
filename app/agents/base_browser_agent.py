from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass(frozen=True)
class BrowserRecoveryResult:
    attempted: bool
    recovered: bool
    reason: str
    actions: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


class BaseBrowserAgent(Protocol):
    name: str

    async def recover(self, *, page: Any, page_url: str, reason: str) -> BrowserRecoveryResult:
        """Recover a browser page, then return control to Playwright interception."""
