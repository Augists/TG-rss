"""Scraper and HTML parser for public Telegram channels (https://t.me/s/<username>)."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from html import escape
from urllib.parse import urljoin, urlparse

from .dom import Node, parse_html
from .http_client import HttpClient
from .models import ChannelData, InlineButton, LinkPreview, MediaItem, Post

_BG_URL_RE = re.compile(r"""background-image\s*:\s*url\(\s*(['"]?)(.+?)\1\s*\)""", re.I)
_TELEGRAPH_RE = re.compile(r"https?://(?:www\.)?telegra\.ph/([A-Za-z0-9._~%-]+)", re.I)
_BEFORE_RE = re.compile(r"[?&]before=(\d+)")

ALLOWED_TEXT_TAGS = frozenset(
    {
        "b",
        "strong",
        "i",
        "em",
        "u",
        "s",
        "del",
        "ins",
        "code",
        "pre",
        "blockquote",
        "p",
        "ul",
        "ol",
        "li",
        "br",
        "hr",
    }
)
DROP_SUBTREE_TAGS = frozenset({"script", "style", "iframe", "object", "embed", "svg"})


def normalize_url(url: str, base: str = "") -> str:
    raw = url.strip()
    if not raw:
        return ""
    if raw.startswith("//"):
        return "https:" + raw
    if base and (raw.startswith("/") or raw.startswith("?")):
        return urljoin(base, raw)
    parsed = urlparse(raw)
    if parsed.scheme.lower() in {"http", "https"}:
        return raw
    return ""


def extract_bg_image(style: str, base: str = "https://t.me/") -> str:
    if not style:
        return ""
    m = _BG_URL_RE.search(style)
    if not m:
        return ""
    return normalize_url(m.group(2), base=base)


def extract_clean_text(node: Node | None, preserve_breaks: bool = False) -> str:
    """Extract clean Unicode text from a node, collapsing Telegram emoji wrappers."""
    if node is None:
        return ""
    parts: list[str] = []

    def _walk(n: Node) -> None:
        if n.is_text:
            parts.append(n.text)
            return
        if n.tag in DROP_SUBTREE_TAGS:
            return
        if preserve_breaks and n.tag == "br":
            parts.append("\n")
            return
        for c in n.children:
            _walk(c)
        if preserve_breaks and n.tag in {"p", "div", "blockquote", "li"}:
            parts.append("\n")

    _walk(node)
    text = "".join(parts)
    if preserve_breaks:
        lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in text.splitlines()]
        return "\n".join(lines).strip()
    return re.sub(r"\s+", " ", text).strip()


def sanitize_message_html(node: Node, channel_url: str) -> tuple[str, list[str]]:
    """Sanitize Telegram message HTML and collect discovered links."""
    found_links: list[str] = []

    def _render(n: Node) -> str:
        if n.is_text:
            return escape(n.text, quote=False)
        if n.tag in DROP_SUBTREE_TAGS:
            return ""
        # Telegram renders standard/custom emojis as <tg-emoji><i class="emoji" style="background-image:..."><b>🔥</b></i></tg-emoji>
        if n.tag == "tg-emoji" or (n.tag == "i" and n.has_class("emoji")):
            return escape(extract_clean_text(n), quote=False)
        if n.tag == "tg-spoiler":
            inner = "".join(_render(c) for c in n.children)
            return f"<details><summary>剧透内容</summary>{inner}</details>"
        if n.tag == "br":
            return "<br/>"
        if n.tag == "hr":
            return "<hr/>"
        if n.tag == "a":
            href = normalize_url(n.attr("href"), base=channel_url)
            inner = "".join(_render(c) for c in n.children)
            if not href:
                return inner
            found_links.append(href)
            return f'<a href="{escape(href, quote=True)}">{inner}</a>'
        if n.tag == "pre":
            inner = "".join(_render(c) for c in n.children)
            return f"<pre>{inner}</pre>"
        if n.tag == "blockquote":
            inner = "".join(_render(c) for c in n.children)
            return f"<blockquote>{inner}</blockquote>"
        if n.tag in ALLOWED_TEXT_TAGS:
            inner = "".join(_render(c) for c in n.children)
            return f"<{n.tag}>{inner}</{n.tag}>"
        # Unwrap unknown spans/divs while preserving children
        return "".join(_render(c) for c in n.children)

    html_out = "".join(_render(c) for c in node.children).strip()
    return html_out, found_links


def normalize_iso_datetime(dt_str: str) -> str:
    raw = dt_str.strip()
    if not raw:
        return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return raw


def _is_separator_line(line: str) -> bool:
    stripped = re.sub(r"[\s=\-_—–~*#·•|]+", "", line)
    return len(stripped) == 0


def derive_post_title(
    text_plain: str,
    link_preview: LinkPreview | None,
    media: list[MediaItem],
    poll_question: str,
    forwarded_from: str,
    channel: str,
    post_id: int,
    max_len: int = 90,
) -> str:
    candidate = ""
    if text_plain:
        lines = [ln.strip() for ln in text_plain.splitlines() if ln.strip()]
        # Prefer first non-separator, non-bare-URL line if available
        for ln in lines:
            if _is_separator_line(ln):
                continue
            if re.fullmatch(r"https?://\S+", ln) and len(lines) > 1:
                continue
            candidate = ln
            break
        if not candidate and lines:
            candidate = lines[0]

    if not candidate and link_preview and link_preview.title:
        candidate = link_preview.title
    if not candidate and poll_question:
        candidate = f"[投票] {poll_question}"
    if not candidate:
        if any(m.kind == "video" for m in media):
            tag = "[视频]"
        elif any(m.kind == "photo" for m in media):
            tag = "[图片]"
        elif any(m.kind == "document" for m in media):
            doc = next(m for m in media if m.kind == "document")
            tag = f"[文件] {doc.title}".strip()
        elif any(m.kind == "sticker" for m in media):
            tag = "[贴纸]"
        else:
            tag = "[消息]"
        suffix = f" 来自 {forwarded_from}" if forwarded_from else f" {channel} #{post_id}"
        candidate = f"{tag}{suffix}"

    candidate = re.sub(r"\s+", " ", candidate).strip()
    if len(candidate) > max_len:
        candidate = candidate[: max_len - 1].rstrip(" ,;:-—|·") + "…"
    return candidate


def _extract_telegraph_urls(links: list[str], link_preview: LinkPreview | None) -> list[str]:
    seen: set[str] = set()
    urls: list[str] = []
    candidates = list(links)
    if link_preview and link_preview.url:
        candidates.append(link_preview.url)
    for u in candidates:
        m = _TELEGRAPH_RE.match(u.strip())
        if m:
            canonical = f"https://telegra.ph/{m.group(1)}"
            if canonical not in seen:
                seen.add(canonical)
                urls.append(canonical)
    return urls


def _inside_class(node: Node, class_name: str, stop_at: Node) -> bool:
    cur = node.parent
    while cur is not None and cur is not stop_at:
        if cur.has_class(class_name):
            return True
        cur = cur.parent
    return False


def parse_channel_page(
    html: str,
    username: str,
    slug: str,
) -> tuple[ChannelData, int | None]:
    """Parse one HTML page of https://t.me/s/<username> into ChannelData and optional next `before` id."""
    root = parse_html(html)
    channel_web_url = f"https://t.me/s/{username}"
    channel_url = f"https://t.me/{username}"

    # Verify the page is actually a public channel preview
    info_el = root.find("div", "tgme_channel_info")
    msg_wraps = root.find_all("div", "tgme_widget_message_wrap")
    if info_el is None and not msg_wraps:
        raise ValueError(
            f"Channel @{username} has no public web preview at {channel_web_url} "
            "(channel may be private, invalid, or have web preview disabled)."
        )

    title_el = root.find("div", "tgme_channel_info_header_title")
    desc_el = root.find("div", "tgme_channel_info_description")
    title = extract_clean_text(title_el) or f"@{username}"
    description = extract_clean_text(desc_el, preserve_breaks=True)

    avatar_url = ""
    photo_wrap = root.find("i", "tgme_page_photo_image")
    if photo_wrap is not None:
        img = photo_wrap.find("img")
        if img is not None:
            avatar_url = normalize_url(img.attr("src"), base=channel_web_url)
    if not avatar_url:
        og_img = root.find(
            "meta",
            predicate=lambda n: n.attr("property") == "og:image" and bool(n.attr("content")),
        )
        if og_img is not None:
            avatar_url = normalize_url(og_img.attr("content"), base=channel_web_url)

    # Extract pagination pointer (`before=<id>`)
    before_id: int | None = None
    more_link = root.find("a", "tme_messages_more")
    if more_link is not None:
        db = more_link.attr("data-before")
        if db.isdigit():
            before_id = int(db)
        else:
            m = _BEFORE_RE.search(more_link.attr("href"))
            if m:
                before_id = int(m.group(1))
    if before_id is None:
        for a in root.find_all("a"):
            href = a.attr("href")
            if f"/s/{username}" in href.lower() or "?before=" in href:
                m = _BEFORE_RE.search(href)
                if m:
                    before_id = int(m.group(1))
                    break

    posts: list[Post] = []
    for wrap in msg_wraps:
        msg = wrap.find("div", "tgme_widget_message")
        if msg is None or msg.has_class("service_message"):
            continue
        data_post = msg.attr("data-post")
        if "/" not in data_post:
            continue
        _, id_str = data_post.rsplit("/", 1)
        if not id_str.isdigit():
            continue
        post_id = int(id_str)
        post_url = f"https://t.me/{username}/{post_id}"

        # Timestamp
        date_a = msg.find("a", "tgme_widget_message_date")
        time_el = date_a.find("time") if date_a else msg.find("time")
        published_at = normalize_iso_datetime(time_el.attr("datetime") if time_el else "")

        views_el = msg.find("span", "tgme_widget_message_views")
        views = extract_clean_text(views_el)

        # Forwarded header
        forwarded_from = ""
        forwarded_url = ""
        forwarded_author = ""
        fwd_box = msg.find("div", "tgme_widget_message_forwarded_from")
        if fwd_box is not None:
            fwd_name = fwd_box.find(class_name="tgme_widget_message_forwarded_from_name")
            if fwd_name is not None:
                forwarded_from = extract_clean_text(fwd_name)
                if fwd_name.tag == "a":
                    forwarded_url = normalize_url(fwd_name.attr("href"), base=channel_web_url)
            fwd_auth = fwd_box.find(class_name="tgme_widget_message_forwarded_from_author")
            if fwd_auth is not None:
                forwarded_author = extract_clean_text(fwd_auth)

        # Reply box
        reply_to_url = ""
        reply_to_author = ""
        reply_to_text = ""
        reply_box = msg.find("a", "tgme_widget_message_reply")
        if reply_box is not None:
            reply_to_url = normalize_url(reply_box.attr("href"), base=channel_web_url)
            reply_to_author = extract_clean_text(
                reply_box.find(class_name="tgme_widget_message_author_name")
                or reply_box.find(class_name="tgme_widget_message_reply_author")
            )
            reply_to_text = extract_clean_text(
                reply_box.find(class_name="tgme_widget_message_metatext")
                or reply_box.find(class_name="tgme_widget_message_text")
            )

        # Main message text (exclude reply text!)
        text_node = msg.find(
            "div",
            predicate=lambda n: n.has_class("tgme_widget_message_text")
            and (
                n.has_class("js-message_text")
                or not _inside_class(n, "tgme_widget_message_reply", msg)
            ),
        )
        text_html = ""
        text_plain = ""
        found_links: list[str] = []
        if text_node is not None:
            text_html, found_links = sanitize_message_html(text_node, channel_web_url)
            text_plain = extract_clean_text(text_node, preserve_breaks=True)

        # Media items
        media: list[MediaItem] = []
        seen_media_urls: set[str] = set()

        # Photos (single and grouped albums)
        for photo_a in msg.find_all("a", "tgme_widget_message_photo_wrap"):
            if _inside_class(photo_a, "tgme_widget_message_reply", msg):
                continue
            bg = extract_bg_image(photo_a.attr("style"), base=channel_web_url)
            if bg and bg not in seen_media_urls:
                seen_media_urls.add(bg)
                media.append(MediaItem(kind="photo", url=bg))

        # Videos & round videos
        video_nodes = msg.find_all(
            predicate=lambda n: (
                n.has_class("tgme_widget_message_video_player")
                or n.has_class("tgme_widget_message_roundvideo_player")
            )
            and not _inside_class(n, "tgme_widget_message_reply", msg)
        )
        for vnode in video_nodes:
            thumb_el = vnode.find(
                predicate=lambda n: n.has_class("tgme_widget_message_video_thumb")
                or n.has_class("tgme_widget_message_roundvideo_thumb")
            )
            thumb_url = extract_bg_image(thumb_el.attr("style"), base=channel_web_url) if thumb_el else ""
            video_el = vnode.find("video")
            video_url = normalize_url(video_el.attr("src"), base=channel_web_url) if video_el else ""
            dur_el = vnode.find(
                predicate=lambda n: n.has_class("message_video_duration")
                or n.has_class("tgme_widget_message_roundvideo_duration")
            )
            duration = extract_clean_text(dur_el)
            key = thumb_url or video_url or f"video:{post_id}:{len(media)}"
            if key not in seen_media_urls:
                seen_media_urls.add(key)
                media.append(
                    MediaItem(
                        kind="video",
                        url=thumb_url,
                        video_url=video_url,
                        duration=duration,
                    )
                )

        # Fallback thumbnails for unsupported large videos
        if not video_nodes:
            for thumb_el in msg.find_all(class_name="tgme_widget_message_video_thumb"):
                if _inside_class(thumb_el, "tgme_widget_message_reply", msg):
                    continue
                thumb_url = extract_bg_image(thumb_el.attr("style"), base=channel_web_url)
                if thumb_url and thumb_url not in seen_media_urls:
                    seen_media_urls.add(thumb_url)
                    media.append(MediaItem(kind="video", url=thumb_url))

        # Stickers
        for sticker_el in msg.find_all(class_name="tgme_widget_message_sticker"):
            bg = extract_bg_image(sticker_el.attr("style"), base=channel_web_url)
            if not bg:
                img = sticker_el.find("img")
                if img:
                    bg = normalize_url(img.attr("src"), base=channel_web_url)
            if bg and bg not in seen_media_urls:
                seen_media_urls.add(bg)
                media.append(MediaItem(kind="sticker", url=bg))

        # Documents
        for doc_el in msg.find_all(class_name="tgme_widget_message_document_wrap"):
            if _inside_class(doc_el, "tgme_widget_message_reply", msg):
                continue
            doc_title = extract_clean_text(doc_el.find(class_name="tgme_widget_message_document_title"))
            doc_extra = extract_clean_text(doc_el.find(class_name="tgme_widget_message_document_extra"))
            if doc_title or doc_extra:
                media.append(MediaItem(kind="document", title=doc_title, extra=doc_extra))

        # Link preview
        link_preview: LinkPreview | None = None
        lp_node = msg.find("a", "tgme_widget_message_link_preview")
        if lp_node is not None:
            lp_url = normalize_url(lp_node.attr("href"), base=channel_web_url)
            lp_site = extract_clean_text(lp_node.find(class_name="link_preview_site_name"))
            lp_title = extract_clean_text(lp_node.find(class_name="link_preview_title"))
            lp_desc = extract_clean_text(lp_node.find(class_name="link_preview_description"))
            lp_img_node = lp_node.find(
                predicate=lambda n: n.has_class("link_preview_image")
                or n.has_class("link_preview_right_image")
            )
            lp_img = extract_bg_image(lp_img_node.attr("style"), base=channel_web_url) if lp_img_node else ""
            if lp_url or lp_title or lp_desc:
                link_preview = LinkPreview(
                    url=lp_url,
                    site_name=lp_site,
                    title=lp_title,
                    description=lp_desc,
                    image_url=lp_img,
                )

        # Inline URL buttons
        buttons: list[InlineButton] = []
        seen_btn_urls: set[str] = set()
        for btn in msg.find_all("a", "tgme_widget_message_inline_button"):
            btn_url = normalize_url(btn.attr("href"), base=channel_web_url)
            btn_text = extract_clean_text(btn)
            if btn_url and btn_text and btn_url not in seen_btn_urls:
                seen_btn_urls.add(btn_url)
                buttons.append(InlineButton(text=btn_text, url=btn_url))

        # Polls
        poll_question = ""
        poll_options: list[str] = []
        poll_node = msg.find(class_name="tgme_widget_message_poll")
        if poll_node is not None:
            poll_question = extract_clean_text(poll_node.find(class_name="tgme_widget_message_poll_question"))
            for opt in poll_node.find_all(class_name="tgme_widget_message_poll_option_text"):
                txt = extract_clean_text(opt)
                if txt:
                    poll_options.append(txt)

        telegraph_urls = _extract_telegraph_urls(found_links, link_preview)
        post_title = derive_post_title(
            text_plain=text_plain,
            link_preview=link_preview,
            media=media,
            poll_question=poll_question,
            forwarded_from=forwarded_from,
            channel=username,
            post_id=post_id,
        )

        posts.append(
            Post(
                channel=username,
                post_id=post_id,
                url=post_url,
                published_at=published_at,
                title=post_title,
                text_html=text_html,
                text_plain=text_plain,
                forwarded_from=forwarded_from,
                forwarded_url=forwarded_url,
                forwarded_author=forwarded_author,
                reply_to_url=reply_to_url,
                reply_to_author=reply_to_author,
                reply_to_text=reply_to_text,
                views=views,
                media=media,
                link_preview=link_preview,
                buttons=buttons,
                poll_question=poll_question,
                poll_options=poll_options,
                telegraph_urls=telegraph_urls,
            )
        )

    channel_data = ChannelData(
        username=username,
        slug=slug,
        title=title,
        description=description,
        link=channel_url,
        avatar_url=avatar_url,
        posts=posts,
    )
    return channel_data, before_id


def fetch_channel(
    client: HttpClient,
    username: str,
    slug: str,
    *,
    max_items: int = 60,
    max_pages: int = 3,
    existing_posts: dict[int, Post] | None = None,
) -> ChannelData:
    """Fetch a public Telegram channel, paginating backwards as needed and merging with existing posts."""
    existing = existing_posts or {}
    collected: dict[int, Post] = dict(existing)

    base_url = f"https://t.me/s/{username}"
    next_before: int | None = None
    channel_meta: ChannelData | None = None

    for page_idx in range(max_pages):
        url = base_url if next_before is None else f"{base_url}?before={next_before}"
        resp = client.get_text(url)
        page_data, before_id = parse_channel_page(resp.text(), username=username, slug=slug)
        if channel_meta is None:
            channel_meta = page_data

        if not page_data.posts:
            break

        page_ids = {p.post_id for p in page_data.posts}
        overlap_with_existing = bool(existing) and bool(page_ids & set(existing.keys()))

        for post in page_data.posts:
            # Preserve cached data when Telegram transiently omits metadata on repeat scrapes
            prev = existing.get(post.post_id)
            if prev is not None:
                if not post.forwarded_from and prev.forwarded_from:
                    post.forwarded_from = prev.forwarded_from
                    if not post.forwarded_url and prev.forwarded_url:
                        post.forwarded_url = prev.forwarded_url
                if not post.forwarded_author and prev.forwarded_author:
                    post.forwarded_author = prev.forwarded_author
                if prev.telegraph_articles:
                    cached_by_url = {a.url: a for a in prev.telegraph_articles}
                    reused = [cached_by_url[u] for u in post.telegraph_urls if u in cached_by_url]
                    if len(reused) == len(post.telegraph_urls):
                        post.telegraph_articles = reused
            collected[post.post_id] = post

        # Stop paging early once we overlap previous state AND have enough posts
        if len(collected) >= max_items and (page_idx == 0 and overlap_with_existing or not existing):
            break
        if overlap_with_existing and len(collected) >= max_items:
            break
        if before_id is None or before_id == next_before:
            break
        next_before = before_id

    assert channel_meta is not None
    sorted_posts = sorted(collected.values(), key=lambda p: p.post_id, reverse=True)[:max_items]
    channel_meta.posts = sorted_posts
    return channel_meta
