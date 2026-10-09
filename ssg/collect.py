"""Discover posts and pages, parse front matter, sort."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any

import yaml

FRONT_MATTER_RE = re.compile(r"\A---\s*\n(.*?)\n---\s*\n?(.*)\Z", re.DOTALL)


@dataclass
class Document:
    kind: str  # "post" | "page"
    source: Path
    slug: str
    meta: dict[str, Any]
    body: str
    out_name: str  # filename under site/ or site/posts/
    title: str = ""
    subtitle: str = ""
    description: str = ""
    author: str | None = None
    date: date | None = None
    draft: bool = False
    headings: list[dict[str, Any]] = field(default_factory=list)


def parse_front_matter(text: str) -> tuple[dict[str, Any], str]:
    match = FRONT_MATTER_RE.match(text)
    if not match:
        return {}, text
    meta = yaml.safe_load(match.group(1)) or {}
    if not isinstance(meta, dict):
        raise ValueError("Front matter must be a YAML mapping")
    return meta, match.group(2)


def _parse_date(value: Any) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        return date.fromisoformat(value)
    raise ValueError(f"Unrecognized date value: {value!r}")


def _slug_from_filename(path: Path) -> str:
    return path.stem


def load_document(path: Path, kind: str) -> Document:
    text = path.read_text(encoding="utf-8")
    meta, body = parse_front_matter(text)
    slug = _slug_from_filename(path)
    doc_date = _parse_date(meta.get("date"))
    draft = bool(meta.get("draft", False))
    if kind == "post":
        out_name = f"posts/{slug}.html"
    else:
        out_name = f"{slug}.html"
    return Document(
        kind=kind,
        source=path,
        slug=slug,
        meta=meta,
        body=body,
        out_name=out_name,
        title=str(meta.get("title") or slug),
        subtitle=str(meta.get("subtitle") or ""),
        description=str(meta.get("description") or ""),
        author=meta.get("author"),
        date=doc_date,
        draft=draft,
    )


def collect_posts(content_dir: Path, *, include_drafts: bool = False) -> list[Document]:
    posts_dir = content_dir / "posts"
    docs: list[Document] = []
    if not posts_dir.is_dir():
        return docs
    for path in sorted(posts_dir.glob("*.md")):
        doc = load_document(path, "post")
        if doc.draft and not include_drafts:
            continue
        docs.append(doc)
    docs.sort(key=lambda d: (d.date or date.min, d.slug), reverse=True)
    return docs


def collect_pages(content_dir: Path) -> list[Document]:
    pages_dir = content_dir / "pages"
    docs: list[Document] = []
    if not pages_dir.is_dir():
        return docs
    for path in sorted(pages_dir.glob("*.md")):
        docs.append(load_document(path, "page"))
    return docs
