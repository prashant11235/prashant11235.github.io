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


def format_date_short(d: date | None) -> str:
    if d is None:
        return ""
    months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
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


LINKEDIN_ICON = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16" width="18" height="18" '
    'aria-hidden="true" fill="currentColor"><path d="M0 1.146C0 .513.526 0 1.175 0h13.65C15.474 0 16 '
    ".513 16 1.146v13.708c0 .633-.526 1.146-1.175 1.146H1.175C.526 16 0 15.487 0 14.854V1.146zm4.943 "
    "12.248V6.169H2.542v7.225h2.401zm-1.2-8.212c.837 0 1.358-.554 1.358-1.248-.015-.709-.52-1.248-1.342"
    "-1.248-.822 0-1.359.54-1.359 1.248 0 .694.521 1.248 1.327 1.248h.016zm4.908 8.212V9.359c0-.216.016"
    "-.432.08-.586.173-.431.568-.878 1.232-.878.869 0 1.216.662 1.216 1.634v3.865h2.401V9.25c0-2.22-1.184"
    '-3.252-2.764-3.252-1.274 0-1.845.7-2.165 1.193v.025h-.016a5.54 5.54 0 0 1 .016-.025V6.169h-2.4c.03'
    '.678 0 7.225 0 7.225h2.4z"/></svg>'
)


def social_items(site: dict[str, Any]) -> list[dict[str, Any]]:
    """Social entries in a fixed order, from the normalized config."""
    social = site.get("social") or {}
    order = ["linkedin", "github", "patreon", "rss"]
    keys = [k for k in order if k in social] + [k for k in social if k not in order]
    return [social[k] for k in keys if social[k].get("url")]


def social_html(site: dict[str, Any], base_url: str) -> str:
    """Icon links for the header. Patreon is shown as text elsewhere, so it is skipped here."""
    icons = {"github": GITHUB_ICON, "rss": RSS_ICON, "linkedin": LINKEDIN_ICON}
    parts = []
    for item in social_items(site):
        if item["key"] not in icons:
            continue
        href = html.escape(urljoin(base_url, item["url"]))
        title = item["title"] + (" (placeholder link)" if item["placeholder"] else "")
        cls = "social-link is-placeholder" if item["placeholder"] else "social-link"
        ext = "" if item["key"] == "rss" else ' rel="noopener"'
        parts.append(
            f'<a class="{cls}" href="{href}" title="{html.escape(title)}" '
            f'aria-label="{html.escape(title)}"{ext}>{icons[item["key"]]}</a>'
        )
    return "\n".join(parts)


def patreon_link_html(site: dict[str, Any], cls: str = "nav-patreon") -> str:
    item = (site.get("social") or {}).get("patreon")
    if not item or not item.get("url"):
        return ""
    placeholder = item["placeholder"]
    extra = " is-placeholder" if placeholder else ""
    title = ' title="Placeholder link. Set social.patreon in config/site.yaml."' if placeholder else ""
    badge = '<span class="placeholder-badge">placeholder</span>' if placeholder else ""
    return (
        f'<a class="{cls}{extra}" href="{html.escape(item["url"])}" rel="noopener"{title}>'
        f"<span>Patreon</span>{badge}</a>"
    )


def footer_links_html(site: dict[str, Any], base_url: str) -> str:
    parts = []
    for item in social_items(site):
        href = html.escape(urljoin(base_url, item["url"]))
        badge = ' <span class="placeholder-badge">placeholder</span>' if item["placeholder"] else ""
        parts.append(f'<a href="{href}" rel="noopener">{html.escape(item["title"])}</a>{badge}')
    return " ".join(f"<span class=\"footer-link\">{p}</span>" for p in parts)


def reading_minutes(html_body: str) -> int:
    """Estimate reading time. Prose counts in full, code at a quarter, diagrams add a pause."""
    code_blocks = re.findall(r'<div class="code-block".*?</pre></div>\s*</div>', html_body, flags=re.DOTALL)
    rest = html_body
    code_words = 0
    for block in code_blocks:
        rest = rest.replace(block, " ")
        code_words += len(re.sub(r"<[^>]+>", " ", block).split())
    prose_words = len(re.sub(r"<[^>]+>", " ", rest).split())
    pauses = html_body.count("<figure") + html_body.count('class="mermaid"')
    seconds = prose_words / 230 * 60 + code_words / 230 * 60 * 0.25 + pauses * 12
    return max(1, round(seconds / 60))


def tags_of(doc: Any) -> list[str]:
    """Tags from front matter: a YAML list or a comma separated string."""
    raw = doc.meta.get("tags") or []
    if isinstance(raw, str):
        raw = [t for t in raw.split(",")]
    seen: list[str] = []
    for t in raw:
        t = str(t).strip()
        if t and t.lower() not in [x.lower() for x in seen]:
            seen.append(t)
    return seen


def tag_slug(tag: str) -> str:
    slug = re.sub(r"[^\w\s-]", "", tag.lower().strip(), flags=re.UNICODE)
    return re.sub(r"[\s_]+", "-", slug).strip("-") or "tag"


def tag_chips_html(tags: list[str], base_url: str, counts: dict[str, int] | None = None) -> str:
    if not tags:
        return ""
    chips = []
    for t in tags:
        href = html.escape(urljoin(base_url, f"/tags/{tag_slug(t)}.html"))
        count = f'<span class="tag-count">{counts[t]}</span>' if counts and t in counts else ""
        chips.append(f'<a class="tag" href="{href}">{html.escape(t)}{count}</a>')
    return f'<ul class="tag-list">' + "".join(f"<li>{c}</li>" for c in chips) + "</ul>"


def popular_posts(posts: list[Any], configured: list[str]) -> list[Any]:
    """Curated, since there are no analytics: slugs from config first, then posts marked popular."""
    by_slug = {p.slug: p for p in posts}
    out: list[Any] = []
    for slug in configured:
        # Accept the slug with or without the date prefix.
        post = by_slug.get(str(slug)) or next(
            (p for p in posts if p.slug.endswith(str(slug))), None
        )
        if post and post not in out:
            out.append(post)
    for p in posts:
        if p.meta.get("popular") and p not in out:
            out.append(p)
    return out


def post_list_html(posts: list[Any], base_url: str, minutes: dict[str, int] | None = None) -> str:
    minutes = minutes or {}
    parts = ['<ul class="post-list">']
    for p in posts:
        href = urljoin(base_url, f"/posts/{p.slug}.html")
        title = html.escape(p.title)
        desc = html.escape(p.description or "")
        date_str = format_date_short(p.date)
        date_iso = format_date_iso(p.date)
        parts.append('<li class="post-item">')
        parts.append(
            f'<h2 class="post-item-title"><a href="{html.escape(href)}">{title}</a></h2>'
        )
        if desc:
            parts.append(f'<p class="post-item-desc">{desc}</p>')
        bits = []
        if date_str:
            bits.append(f'<time class="meta-line" datetime="{date_iso}">{date_str}</time>')
        if p.slug in minutes:
            bits.append(f'<span class="meta-line">{minutes[p.slug]} min</span>')
        if bits:
            parts.append(f'<p class="post-item-date">{"".join(bits)}</p>')
        parts.append(tag_chips_html(tags_of(p), base_url))
        parts.append("</li>")
    parts.append("</ul>")
    return "\n".join(parts)


def post_nav_html(prev_post: Any | None, next_post: Any | None, base_url: str) -> str:
    """Older/newer post links shown at the end of an article."""
    if prev_post is None and next_post is None:
        return ""

    def link(post: Any, cls: str, label: str) -> str:
        href = html.escape(urljoin(base_url, f"/posts/{post.slug}.html"))
        return (
            f'<a class="{cls}" href="{href}" rel="{"prev" if cls == "post-nav-prev" else "next"}">'
            f'<span class="post-nav-label">{label}</span>'
            f'<span class="post-nav-title">{html.escape(post.title)}</span></a>'
        )

    left = link(prev_post, "post-nav-prev", "Older post") if prev_post else "<span></span>"
    right = link(next_post, "post-nav-next", "Newer post") if next_post else "<span></span>"
    return f'<nav class="post-nav" aria-label="More posts">{left}{right}</nav>'
