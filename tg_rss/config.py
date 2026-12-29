"""Configuration loader for config.toml (pure stdlib tomllib)."""

from __future__ import annotations

import os
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path


def _sanitize_slug(raw: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", raw.strip().lower()).strip("-")
    if not slug:
        raise ValueError(f"Cannot derive valid feed slug from {raw!r}")
    return slug


def normalize_username(raw: str) -> str:
    """Accept '@Augists', 'Augists', 'https://t.me/Augists', or 'https://t.me/s/Augists'."""
    val = raw.strip()
    val = re.sub(r"^https?://(?:t\.me|telegram\.me|telegram\.dog)/(?:s/)?", "", val, flags=re.I)
    val = val.lstrip("@").split("/")[0].split("?")[0].strip()
    if not re.fullmatch(r"[A-Za-z0-9_]{3,64}", val):
        raise ValueError(f"Invalid Telegram channel username: {raw!r}")
    return val


@dataclass
class ChannelConfig:
    username: str
    slug: str
    title: str = ""
    description: str = ""
    max_items: int | None = None


@dataclass
class SiteConfig:
    title: str = "Telegram RSS"
    description: str = "Public Telegram channels converted to RSS feeds"
    language: str = "zh-CN"
    base_url: str = ""
    url_mode: str = "pages"  # "pages" | "raw"
    custom_domain: str = ""


@dataclass
class FetchConfig:
    max_items: int = 60
    max_pages: int = 3
    timeout: int = 20
    expand_telegraph: bool = True
    max_telegraph_per_post: int = 2


@dataclass
class MediaConfig:
    mirror_images: bool = True
    max_image_size_mb: float = 5.0
    max_total_cache_mb: float = 80.0
    workers: int = 6


@dataclass
class AppConfig:
    site: SiteConfig = field(default_factory=SiteConfig)
    fetch: FetchConfig = field(default_factory=FetchConfig)
    media: MediaConfig = field(default_factory=MediaConfig)
    channels: list[ChannelConfig] = field(default_factory=list)

    def resolved_base_url(self, env: dict[str, str] | None = None) -> str:
        """Resolve public base URL (no trailing slash), or '' if unknown locally."""
        e = env if env is not None else os.environ
        override = (e.get("RSS_BASE_URL") or self.site.base_url).strip().rstrip("/")
        if override:
            return override
        if self.site.custom_domain.strip():
            domain = self.site.custom_domain.strip().removeprefix("https://").removeprefix("http://").rstrip("/")
            return f"https://{domain}"
        gh_repo = (e.get("GITHUB_REPOSITORY") or "").strip()
        if gh_repo and "/" in gh_repo:
            owner, repo = gh_repo.split("/", 1)
            mode = (e.get("RSS_URL_MODE") or self.site.url_mode or "pages").strip().lower()
            if mode == "raw":
                branch = (e.get("RSS_PAGES_BRANCH") or "gh-pages").strip()
                return f"https://raw.githubusercontent.com/{owner}/{repo}/{branch}"
            owner_l = owner.lower()
            if repo.lower() == f"{owner_l}.github.io":
                return f"https://{owner_l}.github.io"
            return f"https://{owner_l}.github.io/{repo}"
        return ""

    def resolved_alt_urls(self, env: dict[str, str] | None = None) -> dict[str, str]:
        """Return both GitHub Pages and Raw GitHub base URLs when GITHUB_REPOSITORY is known."""
        e = env if env is not None else os.environ
        gh_repo = (e.get("GITHUB_REPOSITORY") or "").strip()
        branch = (e.get("RSS_PAGES_BRANCH") or "gh-pages").strip()
        urls: dict[str, str] = {}
        if self.site.custom_domain.strip():
            domain = self.site.custom_domain.strip().removeprefix("https://").removeprefix("http://").rstrip("/")
            urls["pages"] = f"https://{domain}"
        elif gh_repo and "/" in gh_repo:
            owner, repo = gh_repo.split("/", 1)
            owner_l = owner.lower()
            if repo.lower() == f"{owner_l}.github.io":
                urls["pages"] = f"https://{owner_l}.github.io"
            else:
                urls["pages"] = f"https://{owner_l}.github.io/{repo}"
        if gh_repo and "/" in gh_repo:
            owner, repo = gh_repo.split("/", 1)
            urls["raw"] = f"https://raw.githubusercontent.com/{owner}/{repo}/{branch}"
        return urls


def load_config(path: str | Path) -> AppConfig:
    raw = tomllib.loads(Path(path).read_text(encoding="utf-8"))

    site_raw = raw.get("site", {})
    site = SiteConfig(
        title=str(site_raw.get("title", SiteConfig.title)),
        description=str(site_raw.get("description", SiteConfig.description)),
        language=str(site_raw.get("language", SiteConfig.language)),
        base_url=str(site_raw.get("base_url", "")),
        url_mode=str(site_raw.get("url_mode", "pages")).strip().lower(),
        custom_domain=str(site_raw.get("custom_domain", "")),
    )
    if site.url_mode not in {"pages", "raw"}:
        raise ValueError(f"site.url_mode must be 'pages' or 'raw', got {site.url_mode!r}")

    fetch_raw = raw.get("fetch", {})
    fetch = FetchConfig(
        max_items=max(1, int(fetch_raw.get("max_items", FetchConfig.max_items))),
        max_pages=max(1, int(fetch_raw.get("max_pages", FetchConfig.max_pages))),
        timeout=max(5, int(fetch_raw.get("timeout", FetchConfig.timeout))),
        expand_telegraph=bool(fetch_raw.get("expand_telegraph", True)),
        max_telegraph_per_post=max(0, int(fetch_raw.get("max_telegraph_per_post", 2))),
    )

    media_raw = raw.get("media", {})
    media = MediaConfig(
        mirror_images=bool(media_raw.get("mirror_images", True)),
        max_image_size_mb=max(0.1, float(media_raw.get("max_image_size_mb", 5.0))),
        max_total_cache_mb=max(1.0, float(media_raw.get("max_total_cache_mb", 80.0))),
        workers=max(1, min(16, int(media_raw.get("workers", 6)))),
    )

    channels: list[ChannelConfig] = []
    seen_slugs: set[str] = set()
    for entry in raw.get("channels", []):
        username = normalize_username(str(entry["username"]))
        slug = _sanitize_slug(str(entry.get("slug") or username))
        if slug in seen_slugs:
            raise ValueError(f"Duplicate channel slug: {slug!r}")
        seen_slugs.add(slug)
        ch_max = entry.get("max_items")
        channels.append(
            ChannelConfig(
                username=username,
                slug=slug,
                title=str(entry.get("title", "")),
                description=str(entry.get("description", "")),
                max_items=max(1, int(ch_max)) if ch_max is not None else None,
            )
        )

    if not channels:
        raise ValueError("No [[channels]] configured in config.toml")

    return AppConfig(site=site, fetch=fetch, media=media, channels=channels)
