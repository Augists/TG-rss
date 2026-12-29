"""Telegraph (telegra.ph) full-article fetcher and HTML renderer."""

from __future__ import annotations

import logging
import re
from html import escape
from typing import Any
from urllib.parse import quote, urljoin

from .http_client import HttpClient
from .models import TelegraphArticle
from .telegram import normalize_url

logger = logging.getLogger(__name__)

_PATH_RE = re.compile(r"^https?://(?:www\.)?telegra\.ph/([^?#]+)", re.I)

ALLOWED_TELEGRAPH_TAGS = frozenset(
    {
        "p",
        "h3",
        "h4",
        "blockquote",
        "pre",
        "code",
        "ul",
        "ol",
        "li",
        "b",
        "strong",
        "i",
        "em",
        "u",
        "s",
        "aside",
        "figure",
        "figcaption",
        "br",
        "hr",
    }
)


def extract_telegraph_path(url: str) -> str:
    m = _PATH_RE.match(url.strip())
    return m.group(1).strip("/") if m else ""


def render_telegraph_nodes(nodes: Any) -> tuple[str, list[str]]:
    """Render Telegraph Node array JSON into sanitized HTML and collect image URLs."""
    images: list[str] = []
    seen_images: set[str] = set()

    def _walk(node: Any) -> str:
        if isinstance(node, str):
            return escape(node, quote=False)
        if not isinstance(node, dict):
            return ""
        tag = str(node.get("tag", "")).lower()
        attrs = node.get("attrs") or {}
        children = node.get("children") or []

        if tag in {"br", "hr"}:
            return f"<{tag}/>"
        if tag == "img":
            src = str(attrs.get("src", "")).strip()
            if src:
                full = normalize_url(urljoin("https://telegra.ph/", src))
                if full:
                    if full not in seen_images:
                        seen_images.add(full)
                        images.append(full)
                    return f'<img src="{escape(full, quote=True)}" alt=""/>'
            return ""
        if tag == "a":
            href = normalize_url(str(attrs.get("href", "")), base="https://telegra.ph/")
            inner = "".join(_walk(c) for c in children)
            if not href:
                return inner
            return f'<a href="{escape(href, quote=True)}">{inner}</a>'
        if tag in ALLOWED_TELEGRAPH_TAGS:
            inner = "".join(_walk(c) for c in children)
            if tag == "aside":
                return f"<blockquote>{inner}</blockquote>"
            return f"<{tag}>{inner}</{tag}>"
        # Unsupported tags (e.g. iframe/video): skip unsafe elements, unwrap benign containers
        if tag in {"script", "style", "iframe", "video"}:
            return ""
        return "".join(_walk(c) for c in children)

    if not isinstance(nodes, list):
        return "", []
    html = "".join(_walk(n) for n in nodes).strip()
    return html, images


def fetch_telegraph_article(client: HttpClient, url: str) -> TelegraphArticle | None:
    """Fetch and render a telegra.ph article via the official public API."""
    path = extract_telegraph_path(url)
    if not path:
        return None
    api_url = f"https://api.telegra.ph/getPage/{quote(path, safe='/')}?return_content=true"
    try:
        payload = client.get_json(api_url)
    except Exception as exc:
        logger.warning("Failed to fetch Telegraph article %s: %s", url, exc)
        return None

    if not isinstance(payload, dict) or not payload.get("ok"):
        logger.warning("Telegraph API returned non-ok for %s", url)
        return None

    result = payload.get("result") or {}
    html, image_urls = render_telegraph_nodes(result.get("content", []))
    if not html:
        return None

    return TelegraphArticle(
        url=url,
        title=str(result.get("title", "")).strip(),
        author_name=str(result.get("author_name", "")).strip(),
        author_url=normalize_url(str(result.get("author_url", ""))),
        html=html,
        image_urls=image_urls,
    )
