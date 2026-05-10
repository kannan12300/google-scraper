from __future__ import annotations

import argparse
import asyncio
import sys

from app.scrapers.google_trends_browser import collect_google_trends_browser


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

    return parser


async def _run_async(args: argparse.Namespace) -> int:
    if args.command == "collect-google-trends-browser":
        result = await collect_google_trends_browser(region=args.region)

        print(f"Opened page URL: {result.page_url}")
        print(f"Capture folder path: {result.capture_dir}")
        print(f"Total responses seen: {result.total_responses_seen}")
        print(f"Useful responses saved: {result.useful_responses_saved}")
        print("Useful response URLs:")
        for url in result.useful_response_urls:
            print(f"- {url}")
        print(f"Parser extracted count: {result.parser_extracted_count}")

        if result.errors:
            print("Errors:")
            for error in result.errors:
                print(f"- {error}")

        return 0 if result.useful_responses_saved > 0 else 1

    raise ValueError(f"Unknown command: {args.command}")


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return asyncio.run(_run_async(args))


if __name__ == "__main__":
    sys.exit(main())
