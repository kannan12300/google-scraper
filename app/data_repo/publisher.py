from __future__ import annotations

import os
import json
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path


DEFAULT_DATA_REPO_URL = "https://github.com/kannan12300/scraped-data.git"
DEFAULT_DATA_REPO_LOCAL_PATH = Path("../scraped-data")
DEFAULT_NORMALIZED_SOURCE = Path("data/google_trends_normalized")
DEFAULT_DAILY_SOURCE = Path("data/google_trends_daily")
DEFAULT_WEEKLY_SOURCE = Path("data/google_trends_weekly")
DEFAULT_MONTHLY_SOURCE = Path("data/google_trends_monthly")
DEFAULT_EXPORTS_SOURCE = Path("data/google_trends_exports")
DEFAULT_INDEXES_SOURCE = Path("data/indexes")
DATA_REPO_README = """# Scraped Trend Data

This repository stores clean scraped trend snapshots.

Raw browser captures are excluded. Cookies, local sessions, `.env` files, and scraper implementation details are not published here.

Other CLIs and downstream tools should read:

- `google-scraper/google-trends/indexes/latest_global.json`
- `google-scraper/google-trends/exports/latest_global.csv`
- `google-scraper/google-trends/exports/latest_global_ai.jsonl`
- `google-scraper/google-trends/daily-trends/latest.json`
- `google-scraper/google-trends/weekly-trends/latest.json`
- `google-scraper/google-trends/monthly-trends/latest.json`
- `google-scraper/google-trends/regions/{REGION}/latest.json`
"""


@dataclass(frozen=True)
class PublisherConfig:
    repo_url: str = DEFAULT_DATA_REPO_URL
    repo_local_path: Path = DEFAULT_DATA_REPO_LOCAL_PATH
    normalized_source: Path = DEFAULT_NORMALIZED_SOURCE
    daily_source: Path = DEFAULT_DAILY_SOURCE
    weekly_source: Path = DEFAULT_WEEKLY_SOURCE
    monthly_source: Path = DEFAULT_MONTHLY_SOURCE
    exports_source: Path = DEFAULT_EXPORTS_SOURCE
    indexes_source: Path = DEFAULT_INDEXES_SOURCE


@dataclass(frozen=True)
class PublishResult:
    repo_path: Path
    copied_files: list[Path]
    committed: bool
    pushed: bool
    git_status: str
    messages: list[str] = field(default_factory=list)


def load_publisher_config() -> PublisherConfig:
    return PublisherConfig(
        repo_url=os.getenv("DATA_REPO_URL", DEFAULT_DATA_REPO_URL),
        repo_local_path=Path(os.getenv("DATA_REPO_LOCAL_PATH", str(DEFAULT_DATA_REPO_LOCAL_PATH))),
    )


def run_git(args: list[str], *, cwd: Path | None = None, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=str(cwd) if cwd else None,
        text=True,
        capture_output=True,
        check=check,
    )


def ensure_data_repo(config: PublisherConfig) -> list[str]:
    messages: list[str] = []
    repo_path = config.repo_local_path
    if not repo_path.exists():
        repo_path.parent.mkdir(parents=True, exist_ok=True)
        run_git(["clone", config.repo_url, str(repo_path)])
        messages.append(f"cloned {config.repo_url} to {repo_path}")
        return messages

    if not (repo_path / ".git").exists():
        raise RuntimeError(f"DATA_REPO_LOCAL_PATH exists but is not a git repo: {repo_path}")

    remote_result = run_git(["remote"], cwd=repo_path, check=False)
    if remote_result.stdout.strip():
        run_git(["pull", "--ff-only"], cwd=repo_path)
        messages.append(f"pulled latest changes in {repo_path}")
    else:
        messages.append(f"skipped pull; no git remote configured in {repo_path}")
    return messages


def _is_json_file(path: Path) -> bool:
    return path.is_file() and path.suffix.lower() == ".json"


def _safe_remove_tree(path: Path) -> None:
    if path.exists():
        shutil.rmtree(path)
    path.mkdir(parents=True, exist_ok=True)


def _latest_json_file(region_dir: Path) -> Path | None:
    files = sorted(path for path in region_dir.iterdir() if _is_json_file(path))
    if not files:
        return None
    latest_named = region_dir / "latest.json"
    if latest_named.exists():
        return latest_named
    return files[-1]


def normalized_source_has_data(normalized_source: Path) -> bool:
    if not normalized_source.exists():
        return False
    for path in normalized_source.rglob("*.json"):
        if not _is_json_file(path):
            continue
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if isinstance(payload, list) and payload:
            return True
    return False


def copy_normalized_data(source: Path, destination: Path) -> list[Path]:
    copied: list[Path] = []
    _safe_remove_tree(destination)
    for region_dir in sorted(path for path in source.iterdir() if path.is_dir()):
        latest = _latest_json_file(region_dir)
        if latest is None:
            continue
        target_dir = destination / region_dir.name.upper()
        target_dir.mkdir(parents=True, exist_ok=True)
        target = target_dir / "latest.json"
        shutil.copy2(latest, target)
        copied.append(target)
    return copied


def copy_tree_files(source: Path, destination: Path) -> list[Path]:
    copied: list[Path] = []
    _safe_remove_tree(destination)
    if not source.exists():
        return copied

    for file_path in sorted(path for path in source.rglob("*") if path.is_file()):
        if file_path.name == ".env" or ".env" in file_path.name:
            continue
        relative = file_path.relative_to(source)
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(file_path, target)
        copied.append(target)
    return copied


def ensure_data_repo_readme(repo_path: Path) -> bool:
    readme_path = repo_path / "README.md"
    if readme_path.exists():
        return False
    readme_path.write_text(DATA_REPO_README, encoding="utf-8")
    return True


def publish_trends_data(
    *,
    push: bool = False,
    message: str = "data: update Google Trends snapshot",
    config: PublisherConfig | None = None,
) -> PublishResult:
    config = config or load_publisher_config()
    repo_path = config.repo_local_path
    messages = ensure_data_repo(config)

    if not normalized_source_has_data(config.normalized_source):
        raise RuntimeError(f"Refusing to publish: normalized data folder is empty: {config.normalized_source}")

    copied_files: list[Path] = []
    readme_created = ensure_data_repo_readme(repo_path)
    if readme_created:
        copied_files.append(repo_path / "README.md")

    google_trends_dir = repo_path / "google-scraper" / "google-trends"
    copied_files.extend(copy_tree_files(config.daily_source, google_trends_dir / "daily-trends"))
    copied_files.extend(copy_tree_files(config.weekly_source, google_trends_dir / "weekly-trends"))
    copied_files.extend(copy_tree_files(config.monthly_source, google_trends_dir / "monthly-trends"))
    copied_files.extend(copy_normalized_data(config.normalized_source, google_trends_dir / "regions"))
    copied_files.extend(copy_tree_files(config.exports_source, google_trends_dir / "exports"))
    copied_files.extend(copy_tree_files(config.indexes_source, google_trends_dir / "indexes"))

    run_git(["add", "README.md", "google-scraper"], cwd=repo_path)
    diff_result = run_git(["diff", "--cached", "--quiet"], cwd=repo_path, check=False)
    committed = diff_result.returncode != 0
    if committed:
        run_git(["commit", "-m", message], cwd=repo_path)
        messages.append(f"committed data repo changes with message: {message}")
    else:
        messages.append("no data repo changes to commit")

    pushed = False
    if push:
        run_git(["push"], cwd=repo_path)
        pushed = True
        messages.append("pushed data repo changes")

    status = run_git(["status", "--short"], cwd=repo_path).stdout
    return PublishResult(
        repo_path=repo_path,
        copied_files=copied_files,
        committed=committed,
        pushed=pushed,
        git_status=status,
        messages=messages,
    )
