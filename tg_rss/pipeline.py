"""End-to-end build pipeline: state load -> scrape -> Telegraph -> mirror -> feed output."""

from __future__ import annotations

import hashlib
import json
import logging
import shutil
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import AppConfig
from .feed import (
    build_atom_xml,
    build_index_html,
    build_opml,
    build_rss_xml,
    resolve_asset_url,
)
from .http_client import HttpClient
from .media import mirror_channel_media
from .models import ChannelData, Post, TelegraphArticle
from .telegram import fetch_channel
from .telegraph import fetch_telegraph_article

logger = logging.getLogger(__name__)

STATE_VERSION = 1


@dataclass
class BuildResult:
    changed: bool
    channels_count: int
    total_posts: int
    mirrored_images: int
    content_hash: str
    base_url: str


def load_previous_state(prev_dir: Path | None) -> tuple[dict[str, ChannelData], str]:
    """Load previously persisted state.json -> (channels_by_slug, prev_content_hash)."""
    if prev_dir is None:
        return {}, ""
    state_file = prev_dir / "state.json"
    if not state_file.is_file():
        return {}, ""
    try:
        raw = json.loads(state_file.read_text(encoding="utf-8"))
        channels: dict[str, ChannelData] = {}
        for item in raw.get("channels", []):
            ch = ChannelData.from_dict(item)
            if ch.slug:
                channels[ch.slug] = ch
        return channels, str(raw.get("content_hash", ""))
    except Exception as exc:
        logger.warning("Could not load previous state %s: %s", state_file, exc)
        return {}, ""


def compute_content_hash(
    config: AppConfig,
    channels: list[ChannelData],
    base_url: str,
) -> str:
    """Compute a stable fingerprint ignoring volatile fields like view counts and timestamps."""
    normalized_channels: list[dict[str, Any]] = []
    for ch in channels:
        norm_posts: list[dict[str, Any]] = []
        for p in ch.posts:
            d = p.to_dict()
            d.pop("views", None)
            # Video URLs carry ephemeral Telegram tokens and are not embedded in RSS output
            for m in d.get("media", []):
                m.pop("video_url", None)
            norm_posts.append(d)
        normalized_channels.append(
            {
                "username": ch.username,
                "slug": ch.slug,
                "title": ch.title,
                "description": ch.description,
                "link": ch.link,
                "mirrored_avatar": ch.mirrored_avatar,
                "posts": norm_posts,
            }
        )
    payload = {
        "v": STATE_VERSION,
        "site": {
            "title": config.site.title,
            "description": config.site.description,
            "language": config.site.language,
            "custom_domain": config.site.custom_domain,
            "base_url": base_url,
        },
        "channels": normalized_channels,
    }
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _expand_telegraph_for_channels(
    channels: list[ChannelData],
    *,
    client: HttpClient,
    max_per_post: int,
    workers: int,
) -> None:
    if max_per_post <= 0:
        return

    # Collect unique uncached Telegraph URLs across all posts
    cached_articles: dict[str, TelegraphArticle] = {}
    needed_urls: list[str] = []
    seen_needed: set[str] = set()

    for ch in channels:
        for post in ch.posts:
            for existing in post.telegraph_articles:
                cached_articles[existing.url] = existing
            for u in post.telegraph_urls[:max_per_post]:
                if u not in cached_articles and u not in seen_needed:
                    seen_needed.add(u)
                    needed_urls.append(u)

    if needed_urls:
        logger.info("Expanding %d Telegraph article(s)...", len(needed_urls))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futs = {pool.submit(fetch_telegraph_article, client, u): u for u in needed_urls}
            for fut in as_completed(futs):
                u = futs[fut]
                art = fut.result()
                if art is not None:
                    cached_articles[u] = art

    for ch in channels:
        for post in ch.posts:
            expanded: list[TelegraphArticle] = []
            for u in post.telegraph_urls[:max_per_post]:
                art = cached_articles.get(u)
                if art is not None:
                    expanded.append(
                        TelegraphArticle(
                            url=art.url,
                            title=art.title,
                            author_name=art.author_name,
                            author_url=art.author_url,
                            html=art.html,
                            image_urls=list(art.image_urls),
                            mirrored_images=dict(art.mirrored_images),
                        )
                    )
            post.telegraph_articles = expanded


def build_site(
    config: AppConfig,
    *,
    out_dir: Path,
    prev_dir: Path | None = None,
    base_url_override: str = "",
    force: bool = False,
    client: HttpClient | None = None,
    build_time: datetime | None = None,
) -> BuildResult:
    """Run full RSS build pipeline into out_dir."""
    http = client or HttpClient(timeout=config.fetch.timeout)
    now = build_time or datetime.now(timezone.utc)
    base_url = (base_url_override or config.resolved_base_url()).rstrip("/")
    alt_urls = config.resolved_alt_urls()

    prev_channels, prev_hash = load_previous_state(prev_dir)
    prev_media_dir = (prev_dir / "media") if prev_dir is not None else None

    built_channels: list[ChannelData] = []
    success_count = 0

    for ch_cfg in config.channels:
        prev_ch = prev_channels.get(ch_cfg.slug)
        existing_posts = {p.post_id: p for p in prev_ch.posts} if prev_ch else {}
        ch_max_items = ch_cfg.max_items or config.fetch.max_items

        try:
            logger.info("Fetching channel @%s (max_items=%d)...", ch_cfg.username, ch_max_items)
            ch_data = fetch_channel(
                http,
                ch_cfg.username,
                ch_cfg.slug,
                max_items=ch_max_items,
                max_pages=config.fetch.max_pages,
                existing_posts=existing_posts,
            )
            success_count += 1
        except Exception as exc:
            logger.error("Failed to fetch @%s: %s", ch_cfg.username, exc)
            if prev_ch is not None:
                logger.warning("Keeping previous cached posts for @%s", ch_cfg.username)
                ch_data = prev_ch
            else:
                raise

        if ch_cfg.title:
            ch_data.title = ch_cfg.title
        if ch_cfg.description:
            ch_data.description = ch_cfg.description
        built_channels.append(ch_data)

    if success_count == 0:
        raise RuntimeError("All configured channels failed to fetch.")

    # Expand telegra.ph articles if enabled
    if config.fetch.expand_telegraph:
        _expand_telegraph_for_channels(
            built_channels,
            client=http,
            max_per_post=config.fetch.max_telegraph_per_post,
            workers=config.media.workers,
        )

    # Prepare clean output directory
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    feeds_dir = out_dir / "feeds"
    feeds_dir.mkdir(parents=True, exist_ok=True)

    # Mirror images if enabled
    mirrored_map: dict[str, str] = {}
    if config.media.mirror_images:
        mirrored_map = mirror_channel_media(
            built_channels,
            client=http,
            out_media_dir=out_dir / "media",
            prev_media_dir=prev_media_dir,
            max_image_size_mb=config.media.max_image_size_mb,
            max_total_cache_mb=config.media.max_total_cache_mb,
            workers=config.media.workers,
        )
    else:
        for ch in built_channels:
            ch.mirrored_avatar = ""
            for p in ch.posts:
                for m in p.media:
                    m.mirrored_path = ""
                if p.link_preview:
                    p.link_preview.mirrored_image = ""
                for art in p.telegraph_articles:
                    art.mirrored_images = {}

    content_hash = compute_content_hash(config, built_channels, base_url)
    changed = force or (not prev_hash) or (content_hash != prev_hash)

    # Write per-channel RSS 2.0 and Atom 1.0 feeds
    for ch in built_channels:
        rss_rel = f"feeds/{ch.slug}.xml"
        atom_rel = f"feeds/{ch.slug}.atom.xml"
        rss_self = f"{base_url}/{rss_rel}" if base_url else ""
        atom_self = f"{base_url}/{atom_rel}" if base_url else ""
        avatar = resolve_asset_url(ch.mirrored_avatar, ch.avatar_url, base_url)

        rss_xml = build_rss_xml(
            title=ch.title,
            description=ch.description or f"Telegram channel @{ch.username}",
            link=ch.link,
            self_url=rss_self,
            language=config.site.language,
            posts=ch.posts,
            base_url=base_url,
            out_dir=out_dir,
            image_url=avatar,
            build_time=now,
        )
        (feeds_dir / f"{ch.slug}.xml").write_text(rss_xml, encoding="utf-8")

        atom_xml = build_atom_xml(
            title=ch.title,
            subtitle=ch.description or f"Telegram channel @{ch.username}",
            link=ch.link,
            self_url=atom_self,
            posts=ch.posts,
            base_url=base_url,
            icon_url=avatar,
            build_time=now,
        )
        (feeds_dir / f"{ch.slug}.atom.xml").write_text(atom_xml, encoding="utf-8")

    # Write combined aggregated feed (feeds/all.xml & feeds/all.atom.xml)
    all_posts: list[Post] = []
    for ch in built_channels:
        all_posts.extend(ch.posts)
    all_posts.sort(key=lambda p: (p.published_at, p.post_id), reverse=True)
    all_limit = max(config.fetch.max_items, config.fetch.max_items * min(len(built_channels), 3))
    all_posts = all_posts[:all_limit]

    site_link = base_url or (built_channels[0].link if built_channels else "https://t.me/")
    all_rss = build_rss_xml(
        title=config.site.title,
        description=config.site.description,
        link=site_link,
        self_url=f"{base_url}/feeds/all.xml" if base_url else "",
        language=config.site.language,
        posts=all_posts,
        base_url=base_url,
        out_dir=out_dir,
        image_url=(
            resolve_asset_url(
                built_channels[0].mirrored_avatar, built_channels[0].avatar_url, base_url
            )
            if len(built_channels) == 1
            else ""
        ),
        build_time=now,
    )
    (feeds_dir / "all.xml").write_text(all_rss, encoding="utf-8")

    all_atom = build_atom_xml(
        title=config.site.title,
        subtitle=config.site.description,
        link=site_link,
        self_url=f"{base_url}/feeds/all.atom.xml" if base_url else "",
        posts=all_posts,
        base_url=base_url,
        build_time=now,
    )
    (feeds_dir / "all.atom.xml").write_text(all_atom, encoding="utf-8")

    # Write OPML, index.html, .nojekyll, optional CNAME, and state.json
    (out_dir / "feeds.opml").write_text(
        build_opml(config, built_channels, base_url, build_time=now),
        encoding="utf-8",
    )
    (out_dir / "index.html").write_text(
        build_index_html(config, built_channels, base_url, alt_urls, build_time=now),
        encoding="utf-8",
    )
    (out_dir / ".nojekyll").write_text("", encoding="utf-8")

    if config.site.custom_domain.strip():
        domain = (
            config.site.custom_domain.strip()
            .removeprefix("https://")
            .removeprefix("http://")
            .rstrip("/")
        )
        (out_dir / "CNAME").write_text(domain + "\n", encoding="utf-8")

    state_payload = {
        "version": STATE_VERSION,
        "updated_at": now.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "content_hash": content_hash,
        "base_url": base_url,
        "channels": [ch.to_dict() for ch in built_channels],
    }
    (out_dir / "state.json").write_text(
        json.dumps(state_payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    total_posts = sum(len(ch.posts) for ch in built_channels)
    return BuildResult(
        changed=changed,
        channels_count=len(built_channels),
        total_posts=total_posts,
        mirrored_images=len(mirrored_map),
        content_hash=content_hash,
        base_url=base_url,
    )
