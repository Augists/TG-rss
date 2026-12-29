#!/usr/bin/env python3
"""CLI entrypoint for building Telegram RSS feeds."""

from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tg_rss.config import load_config
from tg_rss.pipeline import build_site


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build static RSS/Atom/OPML feeds from public Telegram channels."
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=ROOT / "config.toml",
        help="Path to config.toml (default: ./config.toml)",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=ROOT / "dist",
        help="Output directory for generated feeds and mirrored media (default: ./dist)",
    )
    parser.add_argument(
        "--prev-dir",
        type=Path,
        default=None,
        help="Optional directory containing previous gh-pages checkout for state/media reuse",
    )
    parser.add_argument(
        "--base-url",
        default="",
        help="Override base URL (default: from config.toml / RSS_BASE_URL / GITHUB_REPOSITORY)",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Mark output as changed even if content hash matches previous state",
    )
    parser.add_argument(
        "--github-output",
        type=Path,
        default=None,
        help="Optional path to $GITHUB_OUTPUT file to write workflow outputs",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="Enable debug logging",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
    )

    config = load_config(args.config)
    result = build_site(
        config,
        out_dir=args.out_dir,
        prev_dir=args.prev_dir,
        base_url_override=args.base_url,
        force=args.force,
    )

    logging.info(
        "Done! channels=%d posts=%d mirrored_images=%d changed=%s hash=%s base_url=%s",
        result.channels_count,
        result.total_posts,
        result.mirrored_images,
        result.changed,
        result.content_hash[:12],
        result.base_url or "(relative)",
    )

    gh_out = args.github_output or (
        Path(os.environ["GITHUB_OUTPUT"]) if os.environ.get("GITHUB_OUTPUT") else None
    )
    if gh_out is not None:
        with gh_out.open("a", encoding="utf-8") as fh:
            fh.write(f"changed={'true' if result.changed else 'false'}\n")
            fh.write(f"channels_count={result.channels_count}\n")
            fh.write(f"total_posts={result.total_posts}\n")
            fh.write(f"mirrored_images={result.mirrored_images}\n")
            fh.write(f"base_url={result.base_url}\n")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
