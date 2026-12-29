"""Lightweight zero-dependency HTML DOM parser built on stdlib html.parser."""

from __future__ import annotations

from dataclasses import dataclass, field
from html import escape
from html.parser import HTMLParser
from typing import Callable, Iterator

VOID_ELEMENTS = frozenset(
    {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "param",
        "source",
        "track",
        "wbr",
    }
)


@dataclass
class Node:
    """An HTML element node (or text node when tag == '#text')."""

    tag: str
    attrs: dict[str, str] = field(default_factory=dict)
    text: str = ""
    children: list[Node] = field(default_factory=list)
    parent: Node | None = field(default=None, repr=False)

    @property
    def is_text(self) -> bool:
        return self.tag == "#text"

    @property
    def classes(self) -> set[str]:
        cls = self.attrs.get("class", "")
        return set(cls.split()) if cls else set()

    def has_class(self, name: str) -> bool:
        return name in self.classes

    def attr(self, name: str, default: str = "") -> str:
        return self.attrs.get(name, default)

    def iter_nodes(self) -> Iterator[Node]:
        yield self
        for child in self.children:
            yield from child.iter_nodes()

    def find_all(
        self,
        tag: str | None = None,
        class_name: str | None = None,
        predicate: Callable[[Node], bool] | None = None,
    ) -> list[Node]:
        result: list[Node] = []
        for node in self.iter_nodes():
            if node is self or node.is_text:
                continue
            if tag is not None and node.tag != tag:
                continue
            if class_name is not None and not node.has_class(class_name):
                continue
            if predicate is not None and not predicate(node):
                continue
            result.append(node)
        return result

    def find(
        self,
        tag: str | None = None,
        class_name: str | None = None,
        predicate: Callable[[Node], bool] | None = None,
    ) -> Node | None:
        for node in self.iter_nodes():
            if node is self or node.is_text:
                continue
            if tag is not None and node.tag != tag:
                continue
            if class_name is not None and not node.has_class(class_name):
                continue
            if predicate is not None and not predicate(node):
                continue
            return node
        return None

    def get_text(self, separator: str = "", preserve_breaks: bool = False) -> str:
        parts: list[str] = []

        def _walk(n: Node) -> None:
            if n.is_text:
                parts.append(n.text)
                return
            if preserve_breaks and n.tag == "br":
                parts.append("\n")
                return
            for child in n.children:
                _walk(child)
            if preserve_breaks and n.tag in {"p", "div", "blockquote", "li", "h1", "h2", "h3", "h4"}:
                parts.append("\n")

        _walk(self)
        if separator:
            return separator.join(p for p in parts if p)
        return "".join(parts)

    def to_html(self) -> str:
        if self.is_text:
            return escape(self.text, quote=False)
        if self.tag == "#root":
            return "".join(c.to_html() for c in self.children)
        attr_str = "".join(
            f' {k}="{escape(v, quote=True)}"' if v != "" else f" {k}"
            for k, v in self.attrs.items()
        )
        if self.tag in VOID_ELEMENTS:
            return f"<{self.tag}{attr_str}/>"
        inner = "".join(c.to_html() for c in self.children)
        return f"<{self.tag}{attr_str}>{inner}</{self.tag}>"


class _DOMBuilder(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = Node(tag="#root")
        self._stack: list[Node] = [self.root]

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag_l = tag.lower()
        attr_dict = {k.lower(): ("" if v is None else v) for k, v in attrs}
        node = Node(tag=tag_l, attrs=attr_dict, parent=self._stack[-1])
        self._stack[-1].children.append(node)
        if tag_l not in VOID_ELEMENTS:
            self._stack.append(node)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag_l = tag.lower()
        attr_dict = {k.lower(): ("" if v is None else v) for k, v in attrs}
        node = Node(tag=tag_l, attrs=attr_dict, parent=self._stack[-1])
        self._stack[-1].children.append(node)

    def handle_endtag(self, tag: str) -> None:
        tag_l = tag.lower()
        if tag_l in VOID_ELEMENTS:
            return
        # Unwind stack to the nearest matching open tag (handles unclosed HTML tags gracefully)
        for i in range(len(self._stack) - 1, 0, -1):
            if self._stack[i].tag == tag_l:
                del self._stack[i:]
                break

    def handle_data(self, data: str) -> None:
        if not data:
            return
        parent = self._stack[-1]
        if parent.children and parent.children[-1].is_text:
            parent.children[-1].text += data
        else:
            parent.children.append(Node(tag="#text", text=data, parent=parent))


def parse_html(html: str) -> Node:
    """Parse HTML string into a root Node."""
    builder = _DOMBuilder()
    builder.feed(html)
    builder.close()
    return builder.root
