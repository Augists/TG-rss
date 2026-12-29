"""Data models for channels, posts, media, and cached Telegraph pages."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class LinkPreview:
    url: str
    site_name: str = ""
    title: str = ""
    description: str = ""
    image_url: str = ""
    mirrored_image: str = ""

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> LinkPreview:
        return cls(
            url=str(data.get("url", "")),
            site_name=str(data.get("site_name", "")),
            title=str(data.get("title", "")),
            description=str(data.get("description", "")),
            image_url=str(data.get("image_url", "")),
            mirrored_image=str(data.get("mirrored_image", "")),
        )


@dataclass
class MediaItem:
    kind: str  # "photo" | "video" | "sticker" | "document"
    url: str = ""  # primary image/thumb URL or direct file URL
    mirrored_path: str = ""  # relative path inside dist/, e.g. "media/abcd1234.jpg"
    video_url: str = ""
    duration: str = ""
    title: str = ""
    extra: str = ""

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MediaItem:
        return cls(
            kind=str(data.get("kind", "photo")),
            url=str(data.get("url", "")),
            mirrored_path=str(data.get("mirrored_path", "")),
            video_url=str(data.get("video_url", "")),
            duration=str(data.get("duration", "")),
            title=str(data.get("title", "")),
            extra=str(data.get("extra", "")),
        )


@dataclass
class InlineButton:
    text: str
    url: str

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> InlineButton:
        return cls(
            text=str(data.get("text", "")),
            url=str(data.get("url", "")),
        )


@dataclass
class TelegraphArticle:
    url: str
    title: str = ""
    author_name: str = ""
    author_url: str = ""
    html: str = ""
    image_urls: list[str] = field(default_factory=list)
    mirrored_images: dict[str, str] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> TelegraphArticle:
        return cls(
            url=str(data.get("url", "")),
            title=str(data.get("title", "")),
            author_name=str(data.get("author_name", "")),
            author_url=str(data.get("author_url", "")),
            html=str(data.get("html", "")),
            image_urls=list(data.get("image_urls", [])),
            mirrored_images=dict(data.get("mirrored_images", {})),
        )


@dataclass
class Post:
    channel: str
    post_id: int
    url: str
    published_at: str  # ISO 8601 UTC string
    title: str = ""
    text_html: str = ""
    text_plain: str = ""
    forwarded_from: str = ""
    forwarded_url: str = ""
    forwarded_author: str = ""
    reply_to_url: str = ""
    reply_to_author: str = ""
    reply_to_text: str = ""
    views: str = ""
    media: list[MediaItem] = field(default_factory=list)
    link_preview: LinkPreview | None = None
    buttons: list[InlineButton] = field(default_factory=list)
    poll_question: str = ""
    poll_options: list[str] = field(default_factory=list)
    telegraph_urls: list[str] = field(default_factory=list)
    telegraph_articles: list[TelegraphArticle] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Post:
        lp = data.get("link_preview")
        return cls(
            channel=str(data.get("channel", "")),
            post_id=int(data["post_id"]),
            url=str(data.get("url", "")),
            published_at=str(data.get("published_at", "")),
            title=str(data.get("title", "")),
            text_html=str(data.get("text_html", "")),
            text_plain=str(data.get("text_plain", "")),
            forwarded_from=str(data.get("forwarded_from", "")),
            forwarded_url=str(data.get("forwarded_url", "")),
            forwarded_author=str(data.get("forwarded_author", "")),
            reply_to_url=str(data.get("reply_to_url", "")),
            reply_to_author=str(data.get("reply_to_author", "")),
            reply_to_text=str(data.get("reply_to_text", "")),
            views=str(data.get("views", "")),
            media=[MediaItem.from_dict(m) for m in data.get("media", [])],
            link_preview=LinkPreview.from_dict(lp) if isinstance(lp, dict) else None,
            buttons=[InlineButton.from_dict(b) for b in data.get("buttons", [])],
            poll_question=str(data.get("poll_question", "")),
            poll_options=list(data.get("poll_options", [])),
            telegraph_urls=list(data.get("telegraph_urls", [])),
            telegraph_articles=[
                TelegraphArticle.from_dict(a)
                for a in data.get("telegraph_articles", [])
            ],
        )


@dataclass
class ChannelData:
    username: str
    slug: str
    title: str
    description: str = ""
    link: str = ""
    avatar_url: str = ""
    mirrored_avatar: str = ""
    posts: list[Post] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ChannelData:
        return cls(
            username=str(data.get("username", "")),
            slug=str(data.get("slug", "")),
            title=str(data.get("title", "")),
            description=str(data.get("description", "")),
            link=str(data.get("link", "")),
            avatar_url=str(data.get("avatar_url", "")),
            mirrored_avatar=str(data.get("mirrored_avatar", "")),
            posts=[Post.from_dict(p) for p in data.get("posts", [])],
        )
