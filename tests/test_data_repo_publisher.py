from __future__ import annotations

import json
import subprocess
from pathlib import Path
from uuid import uuid4

import pytest

from app.data_repo.publisher import (
    DATA_REPO_README,
    PublisherConfig,
    copy_normalized_data,
    publish_trends_data,
)


def run_git(args: list[str], cwd: Path) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)


def make_git_repo(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    run_git(["init"], path)
    run_git(["config", "user.name", "Test"], path)
    run_git(["config", "user.email", "test@example.local"], path)


def test_copy_normalized_data_writes_region_latest_json() -> None:
    root = Path("data/test_publisher") / uuid4().hex
    source = root / "source"
    destination = root / "repo" / "google-trends" / "normalized"
    region_dir = source / "IN"
    region_dir.mkdir(parents=True)
    (region_dir / "20260510T000000Z.json").write_text(json.dumps([{"keyword": "old"}]), encoding="utf-8")
    (region_dir / "20260511T000000Z.json").write_text(json.dumps([{"keyword": "new"}]), encoding="utf-8")

    copied = copy_normalized_data(source, destination)

    target = destination / "IN" / "latest.json"
    assert copied == [target]
    assert json.loads(target.read_text(encoding="utf-8")) == [{"keyword": "new"}]


def test_publish_refuses_empty_normalized_folder() -> None:
    root = Path("data/test_publisher") / uuid4().hex
    data_repo = root / "scraped-data"
    make_git_repo(data_repo)

    config = PublisherConfig(
        repo_url=str(data_repo),
        repo_local_path=data_repo,
        normalized_source=root / "empty-normalized",
        daily_source=root / "daily",
        weekly_source=root / "weekly",
        monthly_source=root / "monthly",
        exports_source=root / "exports",
        indexes_source=root / "indexes",
    )

    with pytest.raises(RuntimeError, match="normalized data folder is empty"):
        publish_trends_data(config=config)


def test_publish_copies_clean_outputs_and_commits_without_push() -> None:
    root = Path("data/test_publisher") / uuid4().hex
    data_repo = root / "scraped-data"
    make_git_repo(data_repo)

    normalized = root / "normalized"
    exports = root / "exports"
    indexes = root / "indexes"
    daily = root / "daily"
    weekly = root / "weekly"
    monthly = root / "monthly"
    raw = root / "google_trends_captured"

    (normalized / "IN").mkdir(parents=True)
    (normalized / "IN" / "20260510T000000Z.json").write_text(
        json.dumps([{"keyword": "trend"}]),
        encoding="utf-8",
    )
    exports.mkdir(parents=True)
    (exports / "latest_global.csv").write_text("keyword,region\ntrend,IN\n", encoding="utf-8")
    indexes.mkdir(parents=True)
    (indexes / "latest_global.json").write_text(json.dumps({"regions": ["IN"]}), encoding="utf-8")
    daily.mkdir(parents=True)
    (daily / "latest.json").write_text(json.dumps({"date": "2026-05-10"}), encoding="utf-8")
    (daily / "2026-05-10.json").write_text(json.dumps({"date": "2026-05-10"}), encoding="utf-8")
    weekly.mkdir(parents=True)
    (weekly / "latest.json").write_text(json.dumps({"week": "2026-20"}), encoding="utf-8")
    monthly.mkdir(parents=True)
    (monthly / "latest.json").write_text(json.dumps({"month": "2026-05"}), encoding="utf-8")
    raw.mkdir(parents=True)
    (raw / "response_001.txt").write_text("raw", encoding="utf-8")

    config = PublisherConfig(
        repo_url=str(data_repo),
        repo_local_path=data_repo,
        normalized_source=normalized,
        daily_source=daily,
        weekly_source=weekly,
        monthly_source=monthly,
        exports_source=exports,
        indexes_source=indexes,
    )

    result = publish_trends_data(config=config, message="data: test update")

    assert (data_repo / "README.md").read_text(encoding="utf-8") == DATA_REPO_README
    base = data_repo / "google-scraper" / "google-trends"
    assert (base / "regions" / "IN" / "latest.json").exists()
    assert (base / "daily-trends" / "latest.json").exists()
    assert (base / "weekly-trends" / "latest.json").exists()
    assert (base / "monthly-trends" / "latest.json").exists()
    assert (base / "exports" / "latest_global.csv").exists()
    assert (base / "indexes" / "latest_global.json").exists()
    assert not (base / "captured").exists()
    assert result.committed is True
    assert result.pushed is False
    assert result.git_status == ""
