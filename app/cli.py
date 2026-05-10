from __future__ import annotations

import argparse
import asyncio
import sys

from app.data_repo.publisher import publish_trends_data
from app.scrapers.google_trends_browser import collect_google_trends_browser
from app.scrapers.google_trends_global import collect_google_trends_global, parse_regions_arg
from app.scrapers.google_trends_pipeline import (
    build_google_trends_all,
    build_google_trends_daily,
    build_google_trends_monthly,
    build_google_trends_weekly,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    subparsers = parser.add_subparsers(dest="command", required=True)

    trends_browser = subparsers.add_parser(
        "collect-google-trends-browser",
        help="Capture Google Trends browser network responses for a region.",
    )
    trends_browser.add_argument(
        "--region",
        default="IN",
        help="Google Trends geo region code, for example IN or US.",
    )
    trends_browser.add_argument(
        "--agent",
        choices=("none", "browser_use"),
        default=None,
        help="Optional recovery agent. Defaults to env configuration and is disabled unless requested.",
    )
    trends_global = subparsers.add_parser(
        "collect-google-trends-global",
        help="Collect Google Trends captures and normalized output across global regions.",
    )
    trends_global.add_argument(
        "--regions",
        default=None,
        help="Comma-separated region override, for example IN,US,AE,GB.",
    )
    trends_global.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Limit the number of regions collected from the selected list.",
    )
    trends_global.add_argument(
        "--agent",
        choices=("none", "browser_use"),
        default=None,
        help="Optional recovery agent. Defaults to env configuration and is disabled unless requested.",
    )
    publish_data = subparsers.add_parser(
        "publish-trends-data",
        help="Publish clean Google Trends outputs to the separate scraped-data repository.",
    )
    publish_data.add_argument(
        "--push",
        action="store_true",
        help="Push the data repository after committing. No push happens unless this flag is present.",
    )
    publish_data.add_argument(
        "--message",
        default="data: update Google Trends snapshot",
        help="Commit message for the data repository.",
    )
    subparsers.add_parser("build-google-trends-daily", help="Build daily Google Trends aggregate files.")
    subparsers.add_parser("build-google-trends-weekly", help="Build weekly Google Trends aggregate files.")
    subparsers.add_parser("build-google-trends-monthly", help="Build monthly Google Trends aggregate files.")
    subparsers.add_parser(
        "build-google-trends-all",
        help="Build daily, weekly, monthly, exports, and indexes.",
    )

    return parser


async def _run_async(args: argparse.Namespace) -> int:
    if args.command == "collect-google-trends-browser":
        result = await collect_google_trends_browser(region=args.region, agent_mode=args.agent)

        print(f"Opened page URL: {result.page_url}")
        print(f"Capture folder path: {result.capture_dir}")
        print(f"Total responses seen: {result.total_responses_seen}")
        print(f"Useful responses saved: {result.useful_responses_saved}")
        print(f"i0OFE payload found: {result.i0ofe_payload_found}")
        print(f"Page failed to load: {result.page_failed_to_load}")
        print(f"Recovery attempted: {result.recovery_attempted}")
        print("Useful response URLs:")
        for url in result.useful_response_urls:
            print(f"- {url}")
        print(f"Parser extracted count: {result.parser_extracted_count}")
        if result.recovery_actions:
            print("Recovery actions:")
            for action in result.recovery_actions:
                print(f"- {action}")

        if result.errors:
            print("Errors:")
            for error in result.errors:
                print(f"- {error}")

        return 0 if result.useful_responses_saved > 0 else 1

    if args.command == "collect-google-trends-global":
        regions = parse_regions_arg(args.regions)
        result = await collect_google_trends_global(
            regions=regions,
            limit=args.limit,
            agent_mode=args.agent,
        )

        print(f"Regions requested: {', '.join(result.regions_requested)}")
        for region_result in result.results:
            status = "success" if region_result.success else "failed"
            print(
                f"{region_result.region}: {status}; "
                f"useful={region_result.useful_responses_saved}; "
                f"i0OFE={region_result.i0ofe_payload_found}; "
                f"normalized={region_result.normalized_count}; "
                f"capture_dir={region_result.capture_dir}; "
                f"normalized_path={region_result.normalized_path}"
            )
            for error in region_result.errors:
                if "[PLAYWRIGHT_CAPTURE]" in error or "[PARSER]" in error or "[RECOVERY_MODE]" in error:
                    print(f"- {error}")

        print(f"Regions completed: {result.regions_completed}")
        print(f"Regions failed: {result.regions_failed}")
        return 0 if result.regions_completed > 0 else 1

    if args.command == "publish-trends-data":
        result = publish_trends_data(push=args.push, message=args.message)

        print(f"Data repo path: {result.repo_path}")
        print("Files copied:")
        for path in result.copied_files:
            print(f"- {path}")
        for message in result.messages:
            print(message)
        print(f"Committed: {result.committed}")
        print(f"Pushed: {result.pushed}")
        print("Final data repo git status:")
        print(result.git_status.rstrip() or "(clean)")
        return 0

    if args.command == "build-google-trends-daily":
        path, payload = build_google_trends_daily()
        print(f"Daily trends path: {path}")
        print(f"Regions: {payload['region_count']}")
        print(f"Total trends: {payload['total_trends']}")
        return 0

    if args.command == "build-google-trends-weekly":
        path, payload = build_google_trends_weekly()
        print(f"Weekly trends path: {path}")
        print(f"Total trends: {payload['total_trends']}")
        return 0

    if args.command == "build-google-trends-monthly":
        path, payload = build_google_trends_monthly()
        print(f"Monthly trends path: {path}")
        print(f"Total trends: {payload['total_trends']}")
        return 0

    if args.command == "build-google-trends-all":
        result = build_google_trends_all()
        print(f"Daily trends path: {result.daily_path}")
        print(f"Weekly trends path: {result.weekly_path}")
        print(f"Monthly trends path: {result.monthly_path}")
        print(f"CSV export path: {result.csv_path}")
        print(f"AI JSONL export path: {result.jsonl_path}")
        print(f"Index path: {result.index_path}")
        print(f"Total trends: {result.total_trends}")
        return 0

    raise ValueError(f"Unknown command: {args.command}")


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return asyncio.run(_run_async(args))


if __name__ == "__main__":
    sys.exit(main())
