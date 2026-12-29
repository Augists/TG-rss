"""RSS 2.0, Atom 1.0, OPML 2.0, and static index.html generators."""

from __future__ import annotations

import mimetypes
import re
from datetime import datetime, timezone
from email.utils import format_datetime
from html import escape
from pathlib import Path
from xml.sax.saxutils import escape as xml_escape

from .config import AppConfig
from .models import ChannelData, Post

# XML 1.0 forbids ASCII control characters except \t (0x09), \n (0x0A), \r (0x0D)
_INVALID_XML_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x84\x86-\x9f]")


def clean_xml_text(text: str) -> str:
    return _INVALID_XML_CHARS_RE.sub("", text or "")


def cdata(html: str) -> str:
    safe = clean_xml_text(html).replace("]]>", "]]]]><![CDATA[>")
    return f"<![CDATA[{safe}]]>"


def xtext(text: str) -> str:
    return xml_escape(clean_xml_text(text))


def xattr(text: str) -> str:
    return xml_escape(clean_xml_text(text), {'"': "&quot;"})


def parse_utc(iso_str: str) -> datetime:
    try:
        dt = datetime.fromisoformat(iso_str.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return datetime.now(timezone.utc)


def format_rfc2822(iso_str: str) -> str:
    return format_datetime(parse_utc(iso_str), usegmt=True)


def resolve_asset_url(rel_path: str, fallback_url: str, base_url: str) -> str:
    if rel_path:
        if base_url:
            return f"{base_url.rstrip('/')}/{rel_path.lstrip('/')}"
        return rel_path.lstrip("/")
    return fallback_url


def _image_mime_type(path_or_url: str) -> str:
    mime, _ = mimetypes.guess_type(path_or_url)
    return mime if mime and mime.startswith("image/") else "image/jpeg"


def render_post_html(post: Post, base_url: str) -> str:
    """Render a Telegram Post into rich, self-contained HTML for RSS/Atom readers."""
    blocks: list[str] = []

    # Forwarded metadata bar
    if post.forwarded_from or post.forwarded_author:
        if post.forwarded_from:
            if post.forwarded_url:
                src = f'<a href="{escape(post.forwarded_url, quote=True)}">{escape(post.forwarded_from)}</a>'
            else:
                src = escape(post.forwarded_from)
            author_suffix = f" ({escape(post.forwarded_author)})" if post.forwarded_author else ""
            blocks.append(f"<p><small>↪ 转发自：{src}{author_suffix}</small></p>")
        else:
            blocks.append(f"<p><small>↪ 转发自：{escape(post.forwarded_author)}</small></p>")

    # Reply context
    if post.reply_to_text or post.reply_to_author:
        r_author = f"<strong>{escape(post.reply_to_author)}</strong>: " if post.reply_to_author else ""
        r_text = escape(post.reply_to_text)
        r_link = (
            f' <a href="{escape(post.reply_to_url, quote=True)}">[查看原消息]</a>'
            if post.reply_to_url
            else ""
        )
        blocks.append(f"<blockquote><small>回复 {r_author}{r_text}{r_link}</small></blockquote>")

    # Main message text
    if post.text_html:
        blocks.append(f"<div>{post.text_html}</div>")

    # Media attachments (photos, video thumbnails, stickers, documents)
    for item in post.media:
        if item.kind in {"photo", "sticker"}:
            img_src = resolve_asset_url(item.mirrored_path, item.url, base_url)
            if img_src:
                blocks.append(
                    f'<p><img src="{escape(img_src, quote=True)}" alt="" loading="lazy" style="max-width:100%;height:auto;"/></p>'
                )
        elif item.kind == "video":
            thumb_src = resolve_asset_url(item.mirrored_path, item.url, base_url)
            dur = f" · {escape(item.duration)}" if item.duration else ""
            parts: list[str] = []
            if thumb_src:
                parts.append(
                    f'<a href="{escape(post.url, quote=True)}"><img src="{escape(thumb_src, quote=True)}" alt="视频缩略图" loading="lazy" style="max-width:100%;height:auto;"/></a><br/>'
                )
            parts.append(
                f'<small>🎬 <a href="{escape(post.url, quote=True)}">视频消息{dur}（在 Telegram 中观看）</a></small>'
            )
            blocks.append(f"<p>{''.join(parts)}</p>")
        elif item.kind == "document":
            extra = f" ({escape(item.extra)})" if item.extra else ""
            blocks.append(
                f'<p>📎 <strong>{escape(item.title or "附件")}</strong>{extra} — '
                f'<a href="{escape(post.url, quote=True)}">在 Telegram 查看</a></p>'
            )

    # Poll
    if post.poll_question:
        opts = "".join(f"<li>{escape(o)}</li>" for o in post.poll_options)
        blocks.append(f"<blockquote><p><strong>📊 投票：{escape(post.poll_question)}</strong></p><ul>{opts}</ul></blockquote>")

    # Link preview card (skip redundant preview description if full Telegraph article was expanded for the same URL)
    expanded_urls = {a.url for a in post.telegraph_articles}
    if post.link_preview and post.link_preview.url not in expanded_urls:
        lp = post.link_preview
        lp_parts: list[str] = []
        if lp.site_name:
            lp_parts.append(f"<small>{escape(lp.site_name)}</small><br/>")
        if lp.title:
            if lp.url:
                lp_parts.append(
                    f'<strong><a href="{escape(lp.url, quote=True)}">{escape(lp.title)}</a></strong>'
                )
            else:
                lp_parts.append(f"<strong>{escape(lp.title)}</strong>")
        if lp.description:
            lp_parts.append(f"<p>{escape(lp.description)}</p>")
        lp_img = resolve_asset_url(lp.mirrored_image, lp.image_url, base_url)
        if lp_img:
            lp_parts.append(
                f'<p><img src="{escape(lp_img, quote=True)}" alt="" loading="lazy" style="max-width:100%;height:auto;"/></p>'
            )
        if lp_parts:
            blocks.append(f"<blockquote>{''.join(lp_parts)}</blockquote>")

    # Expanded Telegraph full articles
    for art in post.telegraph_articles:
        art_html = art.html
        for orig_url, rel_path in art.mirrored_images.items():
            resolved = resolve_asset_url(rel_path, orig_url, base_url)
            if resolved != orig_url:
                art_html = art_html.replace(
                    escape(orig_url, quote=True), escape(resolved, quote=True)
                )
        heading = f"<h3>{escape(art.title)}</h3>" if art.title else ""
        meta = (
            f'<p><small>全文展开自 <a href="{escape(art.url, quote=True)}">Telegraph</a></small></p>'
        )
        blocks.append(f"<hr/>{heading}{meta}{art_html}")

    # Inline buttons
    if post.buttons:
        links_html = " · ".join(
            f'<a href="{escape(b.url, quote=True)}">{escape(b.text)}</a>' for b in post.buttons
        )
        blocks.append(f"<p>🔗 {links_html}</p>")

    # Footer link back to Telegram
    blocks.append(
        f'<p><small><a href="{escape(post.url, quote=True)}">Telegram 原文</a></small></p>'
    )
    return "\n".join(blocks)


def _first_image_for_enclosure(post: Post, base_url: str) -> tuple[str, str] | None:
    """Return (resolved_url, rel_path) of the first image in a post, if any."""
    for item in post.media:
        if item.kind in {"photo", "video"} and (item.mirrored_path or item.url):
            return (
                resolve_asset_url(item.mirrored_path, item.url, base_url),
                item.mirrored_path,
            )
    if post.link_preview and (post.link_preview.mirrored_image or post.link_preview.image_url):
        return (
            resolve_asset_url(
                post.link_preview.mirrored_image, post.link_preview.image_url, base_url
            ),
            post.link_preview.mirrored_image,
        )
    return None


def build_rss_xml(
    *,
    title: str,
    description: str,
    link: str,
    self_url: str,
    language: str,
    posts: list[Post],
    base_url: str,
    out_dir: Path,
    image_url: str = "",
    build_time: datetime | None = None,
) -> str:
    now = build_time or datetime.now(timezone.utc)
    last_build = format_datetime(now.astimezone(timezone.utc), usegmt=True)

    lines: list[str] = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom" '
        'xmlns:content="http://purl.org/rss/1.0/modules/content/" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/">',
        "  <channel>",
        f"    <title>{xtext(title)}</title>",
        f"    <link>{xtext(link)}</link>",
        f"    <description>{xtext(description or title)}</description>",
        f"    <language>{xtext(language)}</language>",
        f"    <lastBuildDate>{last_build}</lastBuildDate>",
        "    <generator>tg-rss (GitHub Actions)</generator>",
    ]
    if self_url:
        lines.append(
            f'    <atom:link href="{xattr(self_url)}" rel="self" type="application/rss+xml"/>'
        )
    if image_url:
        lines.extend(
            [
                "    <image>",
                f"      <url>{xtext(image_url)}</url>",
                f"      <title>{xtext(title)}</title>",
                f"      <link>{xtext(link)}</link>",
                "    </image>",
            ]
        )

    for post in posts:
        body_html = render_post_html(post, base_url)
        creator = post.forwarded_from or post.forwarded_author or f"@{post.channel}"
        pub_date = format_rfc2822(post.published_at)

        lines.append("    <item>")
        lines.append(f"      <title>{xtext(post.title)}</title>")
        lines.append(f"      <link>{xtext(post.url)}</link>")
        lines.append(f'      <guid isPermaLink="true">{xtext(post.url)}</guid>')
        lines.append(f"      <pubDate>{pub_date}</pubDate>")
        lines.append(f"      <dc:creator>{xtext(creator)}</dc:creator>")
        lines.append(f"      <description>{cdata(body_html)}</description>")
        lines.append(f"      <content:encoded>{cdata(body_html)}</content:encoded>")

        enc = _first_image_for_enclosure(post, base_url)
        if enc is not None:
            enc_url, enc_rel = enc
            length = 0
            if enc_rel:
                f = out_dir / enc_rel
                if f.is_file():
                    length = f.stat().st_size
            mime = _image_mime_type(enc_rel or enc_url)
            lines.append(
                f'      <enclosure url="{xattr(enc_url)}" length="{length}" type="{xattr(mime)}"/>'
            )

        lines.append("    </item>")

    lines.extend(["  </channel>", "</rss>", ""])
    return "\n".join(lines)


def build_atom_xml(
    *,
    title: str,
    subtitle: str,
    link: str,
    self_url: str,
    posts: list[Post],
    base_url: str,
    icon_url: str = "",
    build_time: datetime | None = None,
) -> str:
    now = build_time or datetime.now(timezone.utc)
    updated_iso = (
        posts[0].published_at
        if posts and posts[0].published_at
        else now.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    )
    feed_id = self_url or link

    lines: list[str] = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<feed xmlns="http://www.w3.org/2005/Atom">',
        f"  <id>{xtext(feed_id)}</id>",
        f"  <title>{xtext(title)}</title>",
        f"  <subtitle>{xtext(subtitle or title)}</subtitle>",
        f"  <updated>{xtext(updated_iso)}</updated>",
        f'  <link href="{xattr(link)}" rel="alternate" type="text/html"/>',
    ]
    if self_url:
        lines.append(f'  <link href="{xattr(self_url)}" rel="self" type="application/atom+xml"/>')
    if icon_url:
        lines.append(f"  <icon>{xtext(icon_url)}</icon>")

    for post in posts:
        body_html = render_post_html(post, base_url)
        creator = post.forwarded_from or post.forwarded_author or f"@{post.channel}"
        lines.append("  <entry>")
        lines.append(f"    <id>{xtext(post.url)}</id>")
        lines.append(f"    <title>{xtext(post.title)}</title>")
        lines.append(f'    <link href="{xattr(post.url)}" rel="alternate" type="text/html"/>')
        lines.append(f"    <updated>{xtext(post.published_at)}</updated>")
        lines.append(f"    <published>{xtext(post.published_at)}</published>")
        lines.append(f"    <author><name>{xtext(creator)}</name></author>")
        lines.append(f'    <content type="html">{cdata(body_html)}</content>')
        lines.append("  </entry>")

    lines.extend(["</feed>", ""])
    return "\n".join(lines)


def build_opml(
    config: AppConfig,
    channels: list[ChannelData],
    base_url: str,
    build_time: datetime | None = None,
) -> str:
    now = build_time or datetime.now(timezone.utc)
    date_str = format_datetime(now.astimezone(timezone.utc), usegmt=True)
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<opml version="2.0">',
        "  <head>",
        f"    <title>{xtext(config.site.title)}</title>",
        f"    <dateCreated>{date_str}</dateCreated>",
        "  </head>",
        "  <body>",
        f'    <outline text="{xattr(config.site.title)}" title="{xattr(config.site.title)}">',
    ]
    for ch in channels:
        rel = f"feeds/{ch.slug}.xml"
        xml_url = f"{base_url.rstrip('/')}/{rel}" if base_url else rel
        lines.append(
            f'      <outline type="rss" text="{xattr(ch.title)}" title="{xattr(ch.title)}" '
            f'xmlUrl="{xattr(xml_url)}" htmlUrl="{xattr(ch.link)}"/>'
        )
    lines.extend(["    </outline>", "  </body>", "</opml>", ""])
    return "\n".join(lines)


def build_index_html(
    config: AppConfig,
    channels: list[ChannelData],
    base_url: str,
    alt_urls: dict[str, str],
    build_time: datetime | None = None,
) -> str:
    now = build_time or datetime.now(timezone.utc)
    updated_utc = now.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

    channel_cards: list[str] = []
    for ch in channels:
        rss_rel = f"feeds/{ch.slug}.xml"
        atom_rel = f"feeds/{ch.slug}.atom.xml"
        rss_url = f"{base_url}/{rss_rel}" if base_url else rss_rel
        atom_url = f"{base_url}/{atom_rel}" if base_url else atom_rel
        raw_url = f"{alt_urls['raw']}/{rss_rel}" if "raw" in alt_urls else ""

        avatar_src = resolve_asset_url(ch.mirrored_avatar, ch.avatar_url, "")
        avatar_html = (
            f'<img class="avatar" src="{escape(avatar_src, quote=True)}" alt=""/>'
            if avatar_src
            else ""
        )
        raw_row = (
            f'<div class="url-row"><span class="badge">Raw</span>'
            f'<input readonly value="{escape(raw_url, quote=True)}" onclick="this.select()"/>'
            f'<button type="button" onclick="copyInput(this)">复制</button></div>'
            if raw_url and raw_url != rss_url
            else ""
        )
        channel_cards.append(
            f"""
            <section class="card">
              <div class="ch-head">
                {avatar_html}
                <div>
                  <h2>{escape(ch.title)} <span class="handle">@{escape(ch.username)}</span></h2>
                  <p class="desc">{escape(ch.description)}</p>
                  <p class="meta">共收录 {len(ch.posts)} 条 · <a href="{escape(rss_rel, quote=True)}">RSS 2.0</a> · <a href="{escape(atom_rel, quote=True)}">Atom 1.0</a></p>
                </div>
              </div>
              <div class="url-row">
                <span class="badge">RSS</span>
                <input readonly value="{escape(rss_url, quote=True)}" onclick="this.select()"/>
                <button type="button" onclick="copyInput(this)">复制</button>
              </div>
              <div class="url-row">
                <span class="badge">Atom</span>
                <input readonly value="{escape(atom_url, quote=True)}" onclick="this.select()"/>
                <button type="button" onclick="copyInput(this)">复制</button>
              </div>
              {raw_row}
            </section>
            """
        )

    # Latest 30 posts preview across all channels (using relative asset paths so it works on any host/local!)
    all_posts: list[tuple[ChannelData, Post]] = []
    for ch in channels:
        for p in ch.posts:
            all_posts.append((ch, p))
    all_posts.sort(key=lambda pair: (pair[1].published_at, pair[1].post_id), reverse=True)

    preview_items: list[str] = []
    for ch, p in all_posts[:30]:
        rendered = render_post_html(p, base_url="")
        src_badge = f" · 转发自 {escape(p.forwarded_from)}" if p.forwarded_from else ""
        preview_items.append(
            f"""
            <article class="post">
              <header>
                <h3><a href="{escape(p.url, quote=True)}" target="_blank" rel="noopener">{escape(p.title)}</a></h3>
                <div class="post-meta">{escape(ch.title)}{src_badge} · <time datetime="{escape(p.published_at, quote=True)}">{escape(p.published_at)}</time></div>
              </header>
              <div class="post-body">{rendered}</div>
            </article>
            """
        )

    opml_url = f"{base_url}/feeds.opml" if base_url else "feeds.opml"
    all_rss_url = f"{base_url}/feeds/all.xml" if base_url else "feeds/all.xml"

    return f"""<!DOCTYPE html>
<html lang="{escape(config.site.language, quote=True)}">
<head>
  <meta charset="UTF-8"/>
  <meta name="viewport" content="width=device-width, initial-scale=1"/>
  <title>{escape(config.site.title)}</title>
  <link rel="alternate" type="application/rss+xml" title="{escape(config.site.title, quote=True)}" href="feeds/all.xml"/>
  <style>
    :root {{ color-scheme: light dark; --bg:#f6f7f9; --card:#fff; --text:#1a1d21; --muted:#5c6672; --border:#e2e6ec; --accent:#2563eb; }}
    @media (prefers-color-scheme: dark) {{
      :root {{ --bg:#0f1115; --card:#171a21; --text:#e8edf3; --muted:#9aa4b2; --border:#272c36; --accent:#60a5fa; }}
    }}
    * {{ box-sizing: border-box; }}
    body {{ margin:0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "PingFang SC", "Microsoft YaHei", sans-serif; background:var(--bg); color:var(--text); line-height:1.65; }}
    .wrap {{ max-width: 860px; margin: 0 auto; padding: 28px 16px 64px; }}
    header.top {{ margin-bottom: 24px; }}
    header.top h1 {{ margin: 0 0 6px; font-size: 1.7rem; }}
    .sub {{ color: var(--muted); margin: 0 0 12px; font-size: 0.95rem; }}
    .top-links {{ display:flex; gap:12px; flex-wrap:wrap; font-size:0.9rem; }}
    .top-links a {{ color: var(--accent); text-decoration:none; }}
    .top-links a:hover {{ text-decoration:underline; }}
    .card, .post {{ background:var(--card); border:1px solid var(--border); border-radius:12px; padding:18px; margin-bottom:16px; }}
    .ch-head {{ display:flex; gap:14px; align-items:center; margin-bottom:12px; }}
    .avatar {{ width:54px; height:54px; border-radius:50%; object-fit:cover; flex-shrink:0; border:1px solid var(--border); }}
    .ch-head h2 {{ margin:0; font-size:1.15rem; }}
    .handle {{ color:var(--muted); font-weight:normal; font-size:0.9rem; }}
    .desc {{ margin:4px 0; font-size:0.92rem; color:var(--muted); }}
    .meta {{ margin:4px 0 0; font-size:0.85rem; color:var(--muted); }}
    .url-row {{ display:flex; gap:8px; align-items:center; margin-top:8px; }}
    .badge {{ font-size:0.75rem; font-weight:600; padding:3px 8px; border-radius:6px; background:var(--border); min-width:48px; text-align:center; }}
    .url-row input {{ flex:1; min-width:0; padding:6px 10px; border:1px solid var(--border); border-radius:6px; background:var(--bg); color:var(--text); font-family:ui-monospace, SFMono-Regular, Menlo, monospace; font-size:0.82rem; }}
    .url-row button {{ padding:6px 12px; border:1px solid var(--border); border-radius:6px; background:var(--accent); color:#fff; cursor:pointer; font-size:0.82rem; }}
    .section-title {{ margin: 28px 0 12px; font-size: 1.15rem; }}
    .post header h3 {{ margin:0 0 4px; font-size:1.08rem; }}
    .post header h3 a {{ color:var(--text); text-decoration:none; }}
    .post header h3 a:hover {{ color:var(--accent); }}
    .post-meta {{ font-size:0.82rem; color:var(--muted); margin-bottom:10px; }}
    .post-body {{ font-size:0.95rem; overflow-wrap:anywhere; }}
    .post-body a {{ color:var(--accent); }}
    .post-body blockquote {{ margin:10px 0; padding:8px 14px; border-left:3px solid var(--accent); background:var(--bg); border-radius:0 8px 8px 0; }}
    .post-body img {{ max-width:100%; height:auto; border-radius:8px; }}
    .post-body pre {{ overflow:auto; padding:10px; background:var(--bg); border-radius:8px; }}
    footer {{ text-align:center; color:var(--muted); font-size:0.82rem; margin-top:28px; }}
  </style>
</head>
<body>
  <main class="wrap">
    <header class="top">
      <h1>{escape(config.site.title)}</h1>
      <p class="sub">{escape(config.site.description)}</p>
      <div class="top-links">
        <a href="feeds/all.xml">聚合 RSS ({escape(all_rss_url)})</a>
        <a href="feeds.opml">导出 OPML ({escape(opml_url)})</a>
        <span>最后更新：{escape(updated_utc)}</span>
      </div>
    </header>
    {''.join(channel_cards)}
    <h2 class="section-title">最新新闻预览（最近 {len(preview_items)} 条）</h2>
    {''.join(preview_items)}
    <footer>由 GitHub Actions 自动生成 · 无需访问 Telegram 即可阅读</footer>
  </main>
  <script>
    function copyInput(btn) {{
      const input = btn.previousElementSibling;
      if (!input) return;
      navigator.clipboard.writeText(input.value).then(() => {{
        const old = btn.textContent;
        btn.textContent = '已复制';
        setTimeout(() => btn.textContent = old, 1500);
      }});
    }}
    document.querySelectorAll('time[datetime]').forEach(el => {{
      const d = new Date(el.getAttribute('datetime'));
      if (!isNaN(d)) el.textContent = d.toLocaleString();
    }});
  </script>
</body>
</html>
"""
