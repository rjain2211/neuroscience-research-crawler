"""Command-line interface for the Neuroscience Research Crawler.

Usage:
    python cli.py crawl      Run a fresh crawl and save results
    python cli.py serve      Start the Flask REST API
    python cli.py list       Show cached papers in the terminal
    python cli.py stats      Show summary stats in the terminal
"""

import argparse
import json
import logging
import os
import sys

import yaml

from models import Paper
from crawler import Crawler, output_csv, output_md

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)

CONFIG_PATH = os.environ.get("CONFIG_PATH", "config.yaml")


def load_config() -> dict:
    for candidate in [CONFIG_PATH, "config.example.yaml"]:
        if os.path.exists(candidate):
            with open(candidate) as f:
                return yaml.safe_load(f) or {}
    return {}


def cmd_crawl(args) -> None:
    """Run a full crawl and save results."""
    config = load_config()
    keywords = config.get("keywords", ["neuroscience"])
    days = getattr(args, "days", None) or config.get("days_back", 7)

    logger.info("Starting crawl (keywords=%s, days=%d)", keywords, days)

    crawler = Crawler()
    papers = crawler.crawl(keywords=keywords, days=days)

    # Always save JSON cache
    cache_file = config.get("cache_file", "papers_cache.json")
    with open(cache_file, "w") as f:
        json.dump([p.to_dict() for p in papers], f, indent=2)
    logger.info("Saved %d papers to cache: %s", len(papers), cache_file)

    # Optional output in configured format
    output_dir = config.get("output", {}).get("dir", ".")
    output_format = config.get("output", {}).get("format", "json")
    base_name = config.get("output", {}).get("file", "papers_output")

    os.makedirs(output_dir, exist_ok=True)

    if output_format == "csv":
        path = os.path.join(output_dir, f"{base_name}.csv")
        output_csv(papers, path)
    elif output_format == "md":
        path = os.path.join(output_dir, f"{base_name}.md")
        output_md(papers, path)
    elif output_format == "json":
        path = os.path.join(output_dir, f"{base_name}.json")
        with open(path, "w") as f:
            json.dump([p.to_dict() for p in papers], f, indent=2)
        logger.info("Wrote JSON output to %s", path)

    print(f"\n✅ Crawl complete — {len(papers)} papers found")


def cmd_serve(args) -> None:
    """Start the Flask API server."""
    from app import run_server

    run_server()


def cmd_list(args) -> None:
    """Display cached papers in the terminal."""
    config = load_config()
    cache_file = config.get("cache_file", "papers_cache.json")

    if not os.path.exists(cache_file):
        print("📭 No cached papers found. Run 'python cli.py crawl' first.")
        return

    with open(cache_file) as f:
        data = json.load(f)

    papers = [Paper.from_dict(p) for p in data]

    if not papers:
        print("📭 No papers in cache.")
        return

    keyword_filter = getattr(args, "keyword", None)
    source_filter = getattr(args, "source", None)

    if keyword_filter:
        kw = keyword_filter.lower()
        papers = [p for p in papers if any(kw in k.lower() for k in p.keywords)]
    if source_filter:
        papers = [p for p in papers if p.source.lower() == source_filter.lower()]

    print(f"\n{'='*80}")
    print(f"  Neuroscience Research Papers ({len(papers)} total)")
    print(f"{'='*80}\n")

    for i, p in enumerate(papers, 1):
        authors = ", ".join(p.authors[:3])
        if len(p.authors) > 3:
            authors += f" et al."
        print(f"{i:3d}. {p.title}")
        print(f"     Authors: {authors}")
        print(f"     Source:  {p.source} | Date: {p.published_date.strftime('%Y-%m-%d')}")
        if p.doi:
            print(f"     DOI:     {p.doi}")
        if p.keywords:
            print(f"     Tags:    {', '.join(p.keywords[:5])}")
        print()


def cmd_stats(args) -> None:
    """Show summary statistics in the terminal."""
    config = load_config()
    cache_file = config.get("cache_file", "papers_cache.json")

    if not os.path.exists(cache_file):
        print("📭 No cached papers found. Run 'python cli.py crawl' first.")
        return

    with open(cache_file) as f:
        data = json.load(f)

    papers = [Paper.from_dict(p) for p in data]

    if not papers:
        print("📭 No papers in cache.")
        return

    sources = {}
    keywords = {}
    for p in papers:
        sources[p.source] = sources.get(p.source, 0) + 1
        for kw in p.keywords:
            keywords[kw] = keywords.get(kw, 0) + 1

    print(f"\n{'='*60}")
    print(f"  📊 Neuroscience Research Papers — Stats")
    print(f"{'='*60}")
    print(f"  Total papers:  {len(papers)}")
    print()
    print(f"  By Source:")
    for src, count in sorted(sources.items(), key=lambda x: -x[1]):
        print(f"    {src}: {count}")
    if keywords:
        print()
        print(f"  Top Keywords:")
        for kw, count in sorted(keywords.items(), key=lambda x: -x[1])[:10]:
            print(f"    {kw}: {count}")
    print(f"{'='*60}\n")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Neuroscience Research Paper Crawler",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python cli.py crawl                Run a full crawl
  python cli.py crawl --days 14      Last 14 days
  python cli.py serve                Start API on :5000
  python cli.py list                 Show all cached papers
  python cli.py list --keyword brain  Filter by keyword
  python cli.py stats                Show statistics
        """,
    )

    subparsers = parser.add_subparsers(dest="command", help="Available commands")

    # crawl
    crawl_parser = subparsers.add_parser("crawl", help="Run a fresh crawl")
    crawl_parser.add_argument("--days", type=int, default=None, help="Days to look back")

    # serve
    subparsers.add_parser("serve", help="Start the REST API server")

    # list
    list_parser = subparsers.add_parser("list", help="List cached papers")
    list_parser.add_argument("--keyword", type=str, help="Filter by keyword")
    list_parser.add_argument("--source", type=str, help="Filter by source (pubmed/biorxiv)")

    # stats
    subparsers.add_parser("stats", help="Show paper statistics")

    args = parser.parse_args()

    if args.command == "crawl":
        cmd_crawl(args)
    elif args.command == "serve":
        cmd_serve(args)
    elif args.command == "list":
        cmd_list(args)
    elif args.command == "stats":
        cmd_stats(args)
    else:
        parser.print_help()
        sys.exit(1)


if __name__ == "__main__":
    main()
