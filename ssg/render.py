"""Fill HTML templates with a tiny {{key}} replacer (no Jinja2)."""

from __future__ import annotations

import html
import re
from datetime import date, datetime, timezone
from email.utils import format_datetime
from pathlib import Path
from typing import Any

from .config import urljoin

PLACEHOLDER_RE = re.compile(r"\{\{\s*([a-zA-Z0-9_]+)\s*\}\}")

GITHUB_ICON = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16" '
    'width="18" height="18" aria-hidden="true" fill="currentColor">'
    '<path d="M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17'
    ".55-.38 0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94"
    "-.82-1.13-.28-.15-.68-.52-.01-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87.87 "
    "2.33.66.07-.52.28-.87.51-1.07-1.78-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82"
    "-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82.64-.18 1.32-.27 "
    "2-.27.68 0 1.36.09 2 .27 1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 "
    "2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 "
    "1.48 0 1.07-.01 1.93-.01 2.2 0 .21.15.46.55.38A8.013 8.013 0 0 0 16 "
    '8c0-4.42-3.58-8-8-8z"/></svg>'
)

RSS_ICON = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16" '
    'width="18" height="18" aria-hidden="true" fill="currentColor">'
    '<path d="M2 0a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V2a2 2 '
    "0 0 0-2-2H2zm1.5 3.5c4.687 0 8.5 3.813 8.5 8.5h-2A6.5 6.5 0 0 0 3.5 "
    "5.5v-2zm0 4c2.485 0 4.5 2.015 4.5 4.5h-2A2.5 2.5 0 0 0 3.5 9.5v-2zM5 "
    '12.5a1.5 1.5 0 1 1-3 0 1.5 1.5 0 0 1 3 0z"/></svg>'
)


def render_template(template: str, mapping: dict[str, Any]) -> str:
    """Replace {{key}} with string values. Unknown keys become empty string."""

    def repl(m: re.Match[str]) -> str:
        key = m.group(1)
        val = mapping.get(key, "")
        if val is None:
            return ""
        return str(val)

    return PLACEHOLDER_RE.sub(repl, template)


def load_template(theme_dir: Path, name: str) -> str:
    path = theme_dir / "templates" / name
    return path.read_text(encoding="utf-8")


def format_date(d: date | None) -> str:
    if d is None:
        return ""
    months = [
        "January", "February", "March", "April", "May", "June",
        "July", "August", "September", "October", "November", "December",
    ]
    return f"{months[d.month - 1]} {d.day}, {d.year}"


def format_date_iso(d: date | None) -> str:
    if d is None:
        return ""
    return d.isoformat()


def rfc822(d: date | None) -> str:
    if d is None:
        d = date.today()
    dt = datetime(d.year, d.month, d.day, tzinfo=timezone.utc)
    return format_datetime(dt)


def nav_html(nav: list[dict[str, Any]], base_url: str, current: str = "") -> str:
    parts = []
    for item in nav:
        title = html.escape(str(item.get("title") or ""))
        href_raw = str(item.get("href") or "/")
        href = urljoin(base_url, href_raw)
        cls = ' class="active"' if href_raw == current else ""
        parts.append(f'<a href="{html.escape(href)}"{cls}>{title}</a>')
    return "\n".join(parts)


def social_html(social: list[dict[str, Any]], base_url: str) -> str:
    parts = []
    icons = {"github": GITHUB_ICON, "rss": RSS_ICON}
    for item in social:
        title = html.escape(str(item.get("title") or ""))
        href = urljoin(base_url, str(item.get("href") or "#"))
        icon = str(item.get("icon") or "").lower()
        svg = icons.get(icon, "")
        parts.append(
            f'<a class="social-link" href="{html.escape(href)}" '
            f'title="{title}" aria-label="{title}">{svg}</a>'
        )
    return "\n".join(parts)


def post_list_html(posts: list[Any], base_url: str) -> str:
    parts = ['<ul class="post-list">']
    for p in posts:
        href = urljoin(base_url, f"/posts/{p.slug}.html")
        title = html.escape(p.title)
        desc = html.escape(p.description or "")
        date_str = format_date(p.date)
        date_iso = format_date_iso(p.date)
        parts.append('<li class="post-item">')
        parts.append(
            f'<h2 class="post-item-title"><a href="{html.escape(href)}">{title}</a></h2>'
        )
        if desc:
            parts.append(f'<p class="post-item-desc">{desc}</p>')
        if date_str:
            parts.append(
                f'<p class="post-item-date"><time datetime="{date_iso}">{date_str}</time></p>'
            )
        parts.append("</li>")
    parts.append("</ul>")
    return "\n".join(parts)
