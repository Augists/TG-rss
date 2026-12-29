"""Unit and integration tests for tg_rss (pure stdlib unittest)."""

from __future__ import annotations

import json
import tempfile
import unittest
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

from tg_rss.config import AppConfig, ChannelConfig, FetchConfig, MediaConfig, SiteConfig, load_config, normalize_username
from tg_rss.dom import parse_html
from tg_rss.feed import clean_xml_text
from tg_rss.http_client import HttpResponse
from tg_rss.media import detect_image_extension, mirror_channel_media
from tg_rss.pipeline import build_site
from tg_rss.telegram import extract_bg_image, parse_channel_page
from tg_rss.telegraph import render_telegraph_nodes

SAMPLE_JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF" + b"\x00" * 64
SAMPLE_PNG = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" + b"\x00" * 64

SAMPLE_CHANNEL_HTML = """<!DOCTYPE html>
<html>
<head>
  <meta property="og:image" content="https://cdn5.telesco.pe/file/avatar_123.jpg" />
</head>
<body>
  <div class="tgme_channel_info">
    <div class="tgme_channel_info_header_title"><span dir="auto">Augists新闻精选</span></div>
    <div class="tgme_channel_info_description">手工汇集各类新闻频道</div>
  </div>
  <a href="/s/Augists?before=100" class="tme_messages_more" data-before="100"></a>

  <div class="tgme_widget_message_wrap">
    <div class="tgme_widget_message service_message" data-post="Augists/99">
      <div class="tgme_widget_message_text">Channel photo updated</div>
    </div>
  </div>

  <div class="tgme_widget_message_wrap">
    <div class="tgme_widget_message" data-post="Augists/101">
      <div class="tgme_widget_message_forwarded_from">
        Forwarded from <a class="tgme_widget_message_forwarded_from_name" href="https://t.me/hacker_news_zh/10">Hacker News 摘要</a>
        (<span class="tgme_widget_message_forwarded_from_author">editor</span>)
      </div>
      <a class="tgme_widget_message_reply" href="https://t.me/Augists/98">
        <div class="tgme_widget_message_author_name">Someone</div>
        <div class="tgme_widget_message_text js-message_reply_text">Earlier reply text</div>
      </a>
      <a class="tgme_widget_message_link_preview" href="https://telegra.ph/Test-Post-12-29">
        <div class="link_preview_site_name">Telegraph</div>
        <i class="link_preview_right_image" style="background-image:url('https://cdn4.telesco.pe/file/lp_img.jpg')"></i>
        <div class="link_preview_title">测试文章标题</div>
        <div class="link_preview_description">简短预览…</div>
      </a>
      <div class="tgme_widget_message_text js-message_text" dir="auto">
        <a href="https://telegra.ph/Test-Post-12-29" onclick="return confirm('x')"><b>测试文章标题</b></a><br/>
        正文包含表情 <tg-emoji emoji-id="1"><i class="emoji" style="background-image:url('//telegram.org/img/emoji/40/F09F94A5.png')"><b>🔥</b></i></tg-emoji>
        和 <tg-spoiler>隐藏剧透</tg-spoiler>
        以及标签 <a href="?q=%23AI">#AI</a>
        <blockquote expandable>引用一段内容</blockquote>
        控制字符测试\x07 和 CDATA ]]> 结束符
      </div>
      <div class="tgme_widget_message_footer">
        <span class="tgme_widget_message_views">42</span>
        <a class="tgme_widget_message_date" href="https://t.me/Augists/101"><time datetime="2026-12-29T08:41:45+00:00">08:41</time></a>
      </div>
      <div class="tgme_widget_message_inline_keyboard">
        <div class="tgme_widget_message_inline_row">
          <a class="tgme_widget_message_inline_button url_button" href="https://example.com/article"><span>原文</span></a>
          <a class="tgme_widget_message_inline_button url_button" href="https://news.ycombinator.com/item?id=1"><span>评论：99</span></a>
        </div>
      </div>
    </div>
  </div>

  <div class="tgme_widget_message_wrap">
    <div class="tgme_widget_message" data-post="Augists/102">
      <div class="tgme_widget_message_grouped_wrap">
        <a class="tgme_widget_message_photo_wrap" style="background-image:url('https://cdn5.telesco.pe/file/photo_1.jpg')"></a>
        <a class="tgme_widget_message_photo_wrap" style="background-image:url('https://cdn5.telesco.pe/file/photo_2.png')"></a>
      </div>
      <a class="tgme_widget_message_video_player" href="https://t.me/Augists/102">
        <i class="tgme_widget_message_video_thumb" style="background-image:url('https://cdn5.telesco.pe/file/vthumb')"></i>
        <time class="message_video_duration">01:23</time>
      </a>
      <div class="tgme_widget_message_text js-message_text">多图与视频新闻<br/>第二行补充说明</div>
      <div class="tgme_widget_message_footer">
        <span class="tgme_widget_message_views">5</span>
        <a class="tgme_widget_message_date" href="https://t.me/Augists/102"><time datetime="2026-12-29T09:00:00+00:00">09:00</time></a>
      </div>
    </div>
  </div>
</body>
</html>
"""


class FakeHttpClient:
    """In-memory mock HttpClient for deterministic offline tests."""

    def __init__(self, responses: dict[str, tuple[bytes, dict[str, str]]]) -> None:
        self.responses = responses
        self.calls: list[str] = []

    def get(self, url: str, *, headers=None, max_bytes=None) -> HttpResponse:
        self.calls.append(url)
        if url not in self.responses:
            raise RuntimeError(f"Unexpected URL in mock client: {url}")
        body, resp_headers = self.responses[url]
        if max_bytes is not None and len(body) > max_bytes:
            raise RuntimeError(f"Exceeded max_bytes for {url}")
        return HttpResponse(url=url, status=200, headers=resp_headers, body=body)

    def get_text(self, url: str, *, headers=None) -> HttpResponse:
        return self.get(url, headers=headers)

    def get_json(self, url: str, *, headers=None):
        resp = self.get(url, headers=headers)
        return json.loads(resp.text())


class TestConfigAndDom(unittest.TestCase):
    def test_normalize_username(self) -> None:
        self.assertEqual(normalize_username("@Augists"), "Augists")
        self.assertEqual(normalize_username("https://t.me/Augists"), "Augists")
        self.assertEqual(normalize_username("https://t.me/s/Augists?before=10"), "Augists")
        with self.assertRaises(ValueError):
            normalize_username("bad channel name!")

    def test_resolved_base_url_modes(self) -> None:
        cfg = AppConfig(
            site=SiteConfig(url_mode="pages"),
            channels=[ChannelConfig(username="Augists", slug="augists")],
        )
        self.assertEqual(
            cfg.resolved_base_url({"GITHUB_REPOSITORY": "Augists/rss-tg"}),
            "https://augists.github.io/rss-tg",
        )
        self.assertEqual(
            cfg.resolved_base_url({"GITHUB_REPOSITORY": "Augists/augists.github.io"}),
            "https://augists.github.io",
        )
        self.assertEqual(
            cfg.resolved_base_url({"GITHUB_REPOSITORY": "Augists/rss-tg", "RSS_URL_MODE": "raw"}),
            "https://raw.githubusercontent.com/Augists/rss-tg/gh-pages",
        )

    def test_repo_config_toml_loads(self) -> None:
        cfg = load_config(Path(__file__).resolve().parent.parent / "config.toml")
        self.assertGreaterEqual(len(cfg.channels), 1)
        self.assertEqual(cfg.channels[0].username, "Augists")

    def test_dom_unclosed_tags_and_bg_extract(self) -> None:
        root = parse_html("<div class='a b'><p>Hello<br>World</div>")
        div = root.find("div", "a")
        self.assertIsNotNone(div)
        assert div is not None
        self.assertEqual(div.get_text(preserve_breaks=True).strip(), "Hello\nWorld")
        self.assertEqual(
            extract_bg_image("width:100px;background-image:url('//cdn.example.com/a.jpg')"),
            "https://cdn.example.com/a.jpg",
        )


class TestTelegramAndTelegraphParsing(unittest.TestCase):
    def test_parse_channel_page(self) -> None:
        ch, before_id = parse_channel_page(SAMPLE_CHANNEL_HTML, "Augists", "augists")
        self.assertEqual(ch.title, "Augists新闻精选")
        self.assertEqual(ch.avatar_url, "https://cdn5.telesco.pe/file/avatar_123.jpg")
        self.assertEqual(before_id, 100)
        # Service message #99 must be skipped
        self.assertEqual([p.post_id for p in ch.posts], [101, 102])

        p1 = ch.posts[0]
        self.assertEqual(p1.title, "测试文章标题")
        self.assertEqual(p1.forwarded_from, "Hacker News 摘要")
        self.assertEqual(p1.forwarded_author, "editor")
        self.assertEqual(p1.reply_to_text, "Earlier reply text")
        self.assertIn("🔥", p1.text_html)
        self.assertNotIn("telegram.org/img/emoji", p1.text_html)
        self.assertNotIn("onclick", p1.text_html)
        self.assertIn("https://t.me/s/Augists?q=%23AI", p1.text_html)
        self.assertIn("<details><summary>剧透内容</summary>隐藏剧透</details>", p1.text_html)
        self.assertEqual(p1.telegraph_urls, ["https://telegra.ph/Test-Post-12-29"])
        self.assertEqual(len(p1.buttons), 2)
        self.assertIsNotNone(p1.link_preview)
        assert p1.link_preview is not None
        self.assertEqual(p1.link_preview.image_url, "https://cdn4.telesco.pe/file/lp_img.jpg")

        p2 = ch.posts[1]
        self.assertEqual(p2.title, "多图与视频新闻")
        self.assertEqual([m.kind for m in p2.media], ["photo", "photo", "video"])
        self.assertEqual(p2.media[2].duration, "01:23")

    def test_telegraph_renderer(self) -> None:
        html, imgs = render_telegraph_nodes(
            [
                {"tag": "p", "children": ["第一段 ", {"tag": "b", "children": ["加粗"]}]},
                {"tag": "figure", "children": [{"tag": "img", "attrs": {"src": "/file/abc.png"}}]},
                {"tag": "script", "children": ["alert(1)"]},
            ]
        )
        self.assertIn("<p>第一段 <b>加粗</b></p>", html)
        self.assertIn("https://telegra.ph/file/abc.png", html)
        self.assertNotIn("alert(1)", html)
        self.assertEqual(imgs, ["https://telegra.ph/file/abc.png"])

    def test_detect_image_extension_rejects_html(self) -> None:
        self.assertEqual(detect_image_extension(SAMPLE_JPEG), ".jpg")
        self.assertEqual(detect_image_extension(SAMPLE_PNG), ".png")
        self.assertIsNone(detect_image_extension(b"<html><body>404 Not Found</body></html>", "image/jpeg"))


class TestEndToEndPipeline(unittest.TestCase):
    def test_full_build_incremental_reuse_and_no_change_detection(self) -> None:
        telegraph_payload = json.dumps(
            {
                "ok": True,
                "result": {
                    "title": "测试文章标题",
                    "author_name": "Hacker News 摘要",
                    "content": [
                        {"tag": "p", "children": ["这是展开的 Telegraph 全文内容。"]},
                        {"tag": "img", "attrs": {"src": "/file/tg_inline.png"}},
                    ],
                },
            }
        ).encode("utf-8")

        responses = {
            "https://t.me/s/Augists": (SAMPLE_CHANNEL_HTML.encode("utf-8"), {"content-type": "text/html"}),
            "https://api.telegra.ph/getPage/Test-Post-12-29?return_content=true": (
                telegraph_payload,
                {"content-type": "application/json"},
            ),
            "https://cdn5.telesco.pe/file/avatar_123.jpg": (SAMPLE_JPEG, {"content-type": "image/jpeg"}),
            "https://cdn4.telesco.pe/file/lp_img.jpg": (SAMPLE_JPEG, {"content-type": "image/jpeg"}),
            "https://cdn5.telesco.pe/file/photo_1.jpg": (SAMPLE_JPEG, {"content-type": "image/jpeg"}),
            "https://cdn5.telesco.pe/file/photo_2.png": (SAMPLE_PNG, {"content-type": "image/png"}),
            "https://cdn5.telesco.pe/file/vthumb": (SAMPLE_JPEG, {"content-type": "image/jpeg"}),
            "https://telegra.ph/file/tg_inline.png": (SAMPLE_PNG, {"content-type": "image/png"}),
        }

        cfg = AppConfig(
            site=SiteConfig(title="Test Site", description="Desc"),
            fetch=FetchConfig(max_items=20, max_pages=1, expand_telegraph=True),
            media=MediaConfig(mirror_images=True, max_image_size_mb=1.0, max_total_cache_mb=10.0, workers=2),
            channels=[ChannelConfig(username="Augists", slug="augists")],
        )

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            out1 = root / "dist1"
            out2 = root / "dist2"

            client1 = FakeHttpClient(responses)
            res1 = build_site(
                cfg,
                out_dir=out1,
                base_url_override="https://augists.github.io/rss-tg",
                client=client1,
                build_time=datetime(2026, 12, 29, 10, 0, 0, tzinfo=timezone.utc),
            )
            self.assertTrue(res1.changed)
            self.assertEqual(res1.total_posts, 2)
            self.assertEqual(res1.mirrored_images, 6)

            # Validate RSS, Atom, and OPML XML parse strictly with ElementTree (even with \x07 and ]]> in source!)
            rss_text = (out1 / "feeds" / "augists.xml").read_text(encoding="utf-8")
            rss_root = ET.fromstring(rss_text)
            items = rss_root.findall("./channel/item")
            self.assertEqual(len(items), 2)
            self.assertIn("这是展开的 Telegraph 全文内容", rss_text)
            self.assertIn("https://augists.github.io/rss-tg/media/", rss_text)
            # Mirrored images should replace telegram CDN links inside rendered content
            self.assertNotIn("https://cdn5.telesco.pe/file/photo_1.jpg", rss_text)

            atom_root = ET.fromstring((out1 / "feeds" / "augists.atom.xml").read_text(encoding="utf-8"))
            self.assertEqual(len(atom_root.findall("{http://www.w3.org/2005/Atom}entry")), 2)

            opml_root = ET.fromstring((out1 / "feeds.opml").read_text(encoding="utf-8"))
            self.assertIsNotNone(opml_root.find("./body/outline/outline"))

            self.assertTrue((out1 / "index.html").is_file())
            self.assertTrue((out1 / ".nojekyll").is_file())
            self.assertTrue((out1 / "state.json").is_file())

            # Second run with view count changed + Telegram transiently dropping forwarded_from_name
            # -> should reuse cached media & Telegraph, preserve forwarded_from, and report changed=False
            updated_views_html = (
                SAMPLE_CHANNEL_HTML.replace(">42<", ">999<")
                .replace(
                    '<a class="tgme_widget_message_forwarded_from_name" href="https://t.me/hacker_news_zh/10">Hacker News 摘要</a>',
                    '<span class="tgme_widget_message_forwarded_from_name"><span dir="auto"></span></span>',
                )
                .encode("utf-8")
            )
            responses2 = dict(responses)
            responses2["https://t.me/s/Augists"] = (updated_views_html, {"content-type": "text/html"})
            client2 = FakeHttpClient(responses2)

            res2 = build_site(
                cfg,
                out_dir=out2,
                prev_dir=out1,
                base_url_override="https://augists.github.io/rss-tg",
                client=client2,
                build_time=datetime(2026, 12, 29, 10, 30, 0, tzinfo=timezone.utc),
            )
            self.assertFalse(res2.changed)
            # Only the channel HTML page should have been fetched — all 6 images & Telegraph article reused!
            self.assertEqual(client2.calls, ["https://t.me/s/Augists"])
            # Forwarded attribution must be preserved despite transient omission by Telegram
            rss2_text = (out2 / "feeds" / "augists.xml").read_text(encoding="utf-8")
            self.assertIn("Hacker News 摘要", rss2_text)


if __name__ == "__main__":
    unittest.main()
