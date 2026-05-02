"""Flask REST API for the Neuroscience Research Crawler.

Provides endpoints to list cached papers, view stats, and trigger fresh crawls.
"""

import json
import os
import logging
from datetime import datetime, timedelta
from typing import List

from flask import Flask, request, jsonify
import yaml

from models import Paper
from crawler import Crawler

app = Flask(__name__)
logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)

# --- Config loading ---

CONFIG_PATH = os.environ.get("CONFIG_PATH", "config.yaml")


def load_config(path: str = CONFIG_PATH) -> dict:
    """Load YAML config, falling back to config.example.yaml if unavailable."""
    for candidate in [path, "config.example.yaml"]:
        if os.path.exists(candidate):
            with open(candidate) as f:
                return yaml.safe_load(f) or {}
    logger.warning("No config file found; using empty defaults.")
    return {}


config = load_config()
CACHE_FILE = config.get("cache_file", "papers_cache.json")

# --- Cache helpers ---


def _read_cache() -> List[Paper]:
    """Load cached papers from disk."""
    if not os.path.exists(CACHE_FILE):
        return []
    try:
        with open(CACHE_FILE) as f:
            data = json.load(f)
        return [Paper.from_dict(p) for p in data]
    except (json.JSONDecodeError, KeyError, TypeError) as e:
        logger.error("Failed to parse cache: %s", e)
        return []


def _write_cache(papers: List[Paper]) -> None:
    """Persist papers to disk."""
    with open(CACHE_FILE, "w") as f:
        json.dump([p.to_dict() for p in papers], f, indent=2)


# --- API Routes ---


@app.route("/papers", methods=["GET"])
def list_papers():
    """Return cached papers with optional filtering.

    Query params:
        source  – filter by source (pubmed, biorxiv, medrxiv)
        keyword – filter by keyword match
        days    – only papers published within this many days
    """
    papers = _read_cache()
    source = request.args.get("source")
    keyword = request.args.get("keyword")
    days = request.args.get("days")

    if source:
        papers = [p for p in papers if p.source.lower() == source.lower()]
    if keyword:
        kw = keyword.lower()
        papers = [p for p in papers if any(kw in k.lower() for k in p.keywords)]
    if days:
        try:
            cutoff = datetime.now() - timedelta(days=int(days))
            papers = [p for p in papers if p.published_date >= cutoff]
        except (ValueError, TypeError):
            pass

    return jsonify([p.to_dict() for p in papers])


@app.route("/papers/stats", methods=["GET"])
def stats():
    """Return summary statistics about cached papers."""
    papers = _read_cache()
    if not papers:
        return jsonify({"total": 0, "sources": {}, "keywords": {}})

    source_counts = {}
    keyword_counts = {}
    for p in papers:
        source_counts[p.source] = source_counts.get(p.source, 0) + 1
        for kw in p.keywords:
            keyword_counts[kw] = keyword_counts.get(kw, 0) + 1

    return jsonify(
        {
            "total": len(papers),
            "sources": source_counts,
            "keywords": dict(
                sorted(keyword_counts.items(), key=lambda x: -x[1])[:20]
            ),
            "oldest": min(p.published_date for p in papers).isoformat(),
            "newest": max(p.published_date for p in papers).isoformat(),
        }
    )


@app.route("/crawl", methods=["GET"])
def crawl():
    """Trigger a fresh crawl and update the cache."""
    keywords = config.get("keywords", ["neuroscience"])
    days = request.args.get("days", default=config.get("days_back", 7), type=int)

    try:
        crawler = Crawler()
        papers = crawler.crawl(keywords=keywords, days=days)
        _write_cache(papers)
        return jsonify(
            {"status": "ok", "papers_found": len(papers), "cache_file": CACHE_FILE}
        )
    except Exception as e:
        logger.exception("Crawl failed")
        return jsonify({"status": "error", "message": str(e)}), 500


@app.route("/health", methods=["GET"])
def health():
    """Simple health-check endpoint."""
    return jsonify({"status": "healthy"})


# --- Entry point ---


def run_server() -> None:
    """Start the Flask development server."""
    host = config.get("flask", {}).get("host", "0.0.0.0")
    port = config.get("flask", {}).get("port", 5000)
    debug = config.get("flask", {}).get("debug", False)
    logger.info("Starting server on %s:%s (debug=%s)", host, port, debug)
    app.run(host=host, port=port, debug=debug)


if __name__ == "__main__":
    run_server()
