"""Image mirroring into dist/media with reuse, validation, and cache budget control."""

from __future__ import annotations

import hashlib
import logging
import shutil
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from .http_client import HttpClient
from .models import ChannelData

logger = logging.getLogger(__name__)

IMAGE_EXTENSIONS = (".jpg", ".png", ".webp", ".gif")

CONTENT_TYPE_TO_EXT = {
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/gif": ".gif",
}


def detect_image_extension(data: bytes, content_type: str = "") -> str | None:
    """Validate image magic bytes (falling back to Content-Type only if magic matches)."""
    if len(data) < 12:
        return None
    if data[:3] == b"\xff\xd8\xff":
        return ".jpg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return ".gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    # Reject non-image payloads (e.g. HTML error pages)
    ct = content_type.split(";", 1)[0].strip().lower()
    if ct in CONTENT_TYPE_TO_EXT and not data.lstrip().startswith((b"<", b"{")):
        return CONTENT_TYPE_TO_EXT[ct]
    return None


def url_hash(url: str) -> str:
    return hashlib.sha256(url.encode("utf-8")).hexdigest()[:16]


def find_existing_cached_file(prev_media_dir: Path | None, digest: str) -> Path | None:
    if prev_media_dir is None or not prev_media_dir.is_dir():
        return None
    for ext in IMAGE_EXTENSIONS:
        candidate = prev_media_dir / f"{digest}{ext}"
        if candidate.is_file() and candidate.stat().st_size > 0:
            return candidate
    return None


def collect_ordered_image_urls(channels: list[ChannelData]) -> list[str]:
    """Collect unique image URLs ordered by priority: avatars first, then newest posts first."""
    seen: set[str] = set()
    ordered: list[str] = []

    def _add(url: str) -> None:
        if url and url not in seen:
            seen.add(url)
            ordered.append(url)

    for ch in channels:
        _add(ch.avatar_url)

    # Interleave posts across channels sorted by published_at descending so newest posts win cache budget
    all_posts = []
    for ch in channels:
        all_posts.extend(ch.posts)
    all_posts.sort(key=lambda p: (p.published_at, p.post_id), reverse=True)

    for post in all_posts:
        for item in post.media:
            if item.kind in {"photo", "video", "sticker"} and item.url:
                _add(item.url)
        if post.link_preview and post.link_preview.image_url:
            _add(post.link_preview.image_url)
        for art in post.telegraph_articles:
            for img_url in art.image_urls:
                _add(img_url)

    return ordered


def mirror_channel_media(
    channels: list[ChannelData],
    *,
    client: HttpClient,
    out_media_dir: Path,
    prev_media_dir: Path | None = None,
    max_image_size_mb: float = 5.0,
    max_total_cache_mb: float = 80.0,
    workers: int = 6,
) -> dict[str, str]:
    """Mirror referenced images into out_media_dir and attach relative paths onto models.

    Returns a mapping of original image URL -> relative path (e.g. 'media/0123456789abcdef.jpg').
    """
    out_media_dir.mkdir(parents=True, exist_ok=True)
    ordered_urls = collect_ordered_image_urls(channels)
    if not ordered_urls:
        return {}

    max_single_bytes = int(max_image_size_mb * 1024 * 1024)
    max_total_bytes = int(max_total_cache_mb * 1024 * 1024)

    # Stage 1: Reuse already-mirrored files from prev_media_dir, collect missing URLs
    resolved: dict[str, tuple[str, int]] = {}  # url -> (filename, size_bytes)
    to_download: list[tuple[str, str]] = []  # (url, digest)
    staging_files: dict[str, Path] = {}  # url -> source path to copy from prev

    for url in ordered_urls:
        digest = url_hash(url)
        existing = find_existing_cached_file(prev_media_dir, digest)
        if existing is not None:
            size = existing.stat().st_size
            if size <= max_single_bytes:
                resolved[url] = (existing.name, size)
                staging_files[url] = existing
                continue
        to_download.append((url, digest))

    # Stage 2: Download missing images concurrently into memory (capped per file)
    downloaded: dict[str, tuple[str, bytes]] = {}  # url -> (filename, data)

    def _fetch_one(url: str, digest: str) -> tuple[str, str, bytes] | None:
        try:
            resp = client.get(
                url,
                headers={"Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8"},
                max_bytes=max_single_bytes,
            )
            ext = detect_image_extension(resp.body, resp.headers.get("content-type", ""))
            if not ext:
                logger.warning("Skipping non-image response for %s", url)
                return None
            return (url, f"{digest}{ext}", resp.body)
        except Exception as exc:
            logger.warning("Failed to mirror image %s: %s", url, exc)
            return None

    if to_download:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(_fetch_one, u, d) for u, d in to_download]
            for fut in as_completed(futures):
                res = fut.result()
                if res is not None:
                    u, filename, body = res
                    downloaded[u] = (filename, body)

    # Stage 3: Commit files in priority order within total cache budget
    url_to_rel: dict[str, str] = {}
    used_bytes = 0

    for url in ordered_urls:
        if url in staging_files:
            filename, size = resolved[url]
            if used_bytes + size > max_total_bytes:
                continue
            dst = out_media_dir / filename
            if not dst.exists():
                shutil.copy2(staging_files[url], dst)
            used_bytes += size
            url_to_rel[url] = f"media/{filename}"
        elif url in downloaded:
            filename, body = downloaded[url]
            size = len(body)
            if used_bytes + size > max_total_bytes:
                continue
            dst = out_media_dir / filename
            dst.write_bytes(body)
            used_bytes += size
            url_to_rel[url] = f"media/{filename}"

    # Attach mirrored paths back to channel & post models
    for ch in channels:
        ch.mirrored_avatar = url_to_rel.get(ch.avatar_url, "")
        for post in ch.posts:
            for item in post.media:
                item.mirrored_path = url_to_rel.get(item.url, "") if item.url else ""
            if post.link_preview:
                post.link_preview.mirrored_image = url_to_rel.get(post.link_preview.image_url, "")
            for art in post.telegraph_articles:
                art.mirrored_images = {
                    u: url_to_rel[u] for u in art.image_urls if u in url_to_rel
                }

    logger.info(
        "Media mirror complete: %d cached (%d reused, %d downloaded, %.2f MB / %.1f MB budget)",
        len(url_to_rel),
        sum(1 for u in url_to_rel if u in staging_files),
        sum(1 for u in url_to_rel if u in downloaded),
        used_bytes / (1024 * 1024),
        max_total_cache_mb,
    )
    return url_to_rel
