"""Orchestrate a full site build."""

from __future__ import annotations

import argparse
import html
import json
import re
import sys
from pathlib import Path

from .assets import (
    clean_site,
    copy_base_css,
    copy_media,
    copy_static,
    copy_theme_js,
    write_nojekyll,
    write_tokens_css,
)
from .collect import collect_pages, collect_posts
from .config import ROOT, load_site_config, load_theme, urljoin
from .markdown import render_markdown
from .render import (
    format_date,
    format_date_iso,
    load_template,
    nav_html,
    footer_links_html,
    patreon_link_html,
    popular_posts,
    post_list_html,
    post_nav_html,
    reading_minutes,
    render_template,
    rfc822,
    social_html,
    tag_chips_html,
    tag_slug,
    tags_of,
)


def _common_context(site: dict, base_url: str, current_nav: str = "") -> dict:
    return {
        "site_title": html.escape(str(site["title"])),
        "site_description": html.escape(str(site.get("description") or "")),
        "language": html.escape(str(site.get("language") or "en")),
        "base_url": base_url,
        "home_url": urljoin(base_url, "/"),
        "css_tokens": urljoin(base_url, "/css/tokens.css"),
        "css_base": urljoin(base_url, "/css/base.css"),
        "css_code": urljoin(base_url, "/css/code.css"),
        "js_site": urljoin(base_url, "/js/site.js"),
        "font_preload": _font_preload(base_url),
        "nav_links": nav_html(site.get("nav") or [], base_url, current_nav)
        + patreon_link_html(site),
        "favicon": urljoin(base_url, "/favicon.svg"),
        "js_search": urljoin(base_url, "/js/search.js"),
        "social_links": social_html(site, base_url),
        "footer_links": footer_links_html(site, base_url),
        "footer_text": html.escape(str(site["title"])),
        "progress_bar": "",
    }


def _font_preload(base_url: str) -> str:
    fonts = ["source-sans-3-latin-wght-normal.woff2"]
    return "\n  ".join(
        f'<link rel="preload" href="{urljoin(base_url, "/fonts/" + f)}" as="font" '
        f'type="font/woff2" crossorigin>'
        for f in fonts
    )


def _tag_list_html(keys, names, tag_map, base_url, chip: bool = False) -> str:
    out = []
    for k in keys:
        href = html.escape(urljoin(base_url, f"/tags/{k}.html"))
        n = len(tag_map[k])
        if chip:
            out.append(f'<li><a class="tag" href="{href}">{html.escape(names[k])}<span class="tag-count">{n}</span></a></li>')
        else:
            titles = ", ".join(html.escape(p.title) for p in tag_map[k][:2])
            out.append(
                f'<li class="tag-index-item"><a class="tag-index-name" href="{href}">{html.escape(names[k])}'
                f'<span class="tag-count">{n}</span></a></li>'
            )
    return "".join(out)


def _plain_text(body_html: str) -> str:
    text = re.sub(r'<a class="anchor".*?</a>', "", body_html, flags=re.DOTALL)
    text = re.sub(r"<(pre|script|style)\b.*?</\1>", " ", text, flags=re.DOTALL)
    text = re.sub(r'<div class="code-bar">.*?</div>', " ", text, flags=re.DOTALL)
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def _search_entry(doc, body_html: str, headings: list, base_url: str) -> dict:
    """One record of the client-side search index: title, subtitle, tags, headings, excerpt."""
    return {
        "t": doc.title,
        "s": doc.subtitle,
        "g": tags_of(doc),
        "h": [[h["text"], h["id"]] for h in headings],
        "x": _plain_text(body_html)[:3000],
        "u": urljoin(base_url, "/" + doc.out_name),
        "k": doc.kind,
    }


def _head_extras(base_url: str, body_html: str, source: str) -> str:
    """Load KaTeX and Mermaid only on pages that use them."""
    parts = []
    if re.search(r"\$|\\\(|\\\[", source):
        parts.append(_KATEX_HEAD)
    if 'class="mermaid"' in body_html:
        parts.append(
            f'<script type="module" src="{urljoin(base_url, "/js/diagrams.js")}"></script>'
        )
    return "\n  ".join(parts)


def build_site(root: Path | None = None, *, include_drafts: bool = False) -> Path:
    root = root or ROOT
    site_cfg = load_site_config(root)
    theme = load_theme(root)
    base_url = site_cfg["base_url"]
    site_dir = root / "site"
    theme_dir = root / "theme"
    images_cfg = theme.get("images") or {}
    md_opts = {
        "dark_invert": list(images_cfg.get("dark_invert") or []),
        "dark_keep": list(images_cfg.get("dark_keep") or []),
    }

    clean_site(site_dir)
    write_nojekyll(site_dir)
    write_tokens_css(site_dir, theme)
    copy_base_css(root, site_dir)
    copy_theme_js(root, site_dir)
    copy_static(root, site_dir)
    copy_media(root, site_dir)

    posts = collect_posts(root / "content", include_drafts=include_drafts)
    pages = collect_pages(root / "content")

    base_tpl = load_template(theme_dir, "base.html")
    post_tpl = load_template(theme_dir, "post.html")
    page_tpl = load_template(theme_dir, "page.html")
    index_tpl = load_template(theme_dir, "index.html")
    not_found_tpl = load_template(theme_dir, "404.html")

    # Posts. `posts` is newest first, so the next index is the older post.
    (site_dir / "posts").mkdir(parents=True, exist_ok=True)
    minutes: dict[str, int] = {}
    search_entries: list[dict] = []
    for i, post in enumerate(posts):
        body, headings, toc = render_markdown(
            post.body, base_url=base_url, root=root, media_prefix="/media", **md_opts
        )
        minutes[post.slug] = reading_minutes(body)
        search_entries.append(_search_entry(post, body, headings, base_url))
        older = posts[i + 1] if i + 1 < len(posts) else None
        newer = posts[i - 1] if i > 0 else None
        author = post.author or site_cfg.get("author") or ""
        article = render_template(
            post_tpl,
            {
                "title": html.escape(post.title),
                "subtitle_block": (
                    f'<p class="subtitle">{html.escape(post.subtitle)}</p>'
                    if post.subtitle
                    else ""
                ),
                "description_block": (
                    f'<p class="lead">{html.escape(post.description)}</p>'
                    if post.description
                    else ""
                ),
                "author": html.escape(str(author)),
                "date_display": format_date(post.date),
                "date_iso": format_date_iso(post.date),
                "reading_time": f"{minutes[post.slug]} min read",
                "tag_block": tag_chips_html(tags_of(post), base_url),
                "content": body,
                "toc": toc,
                "has_toc": "has-toc" if toc else "no-toc",
                "post_nav": post_nav_html(older, newer, base_url),
            },
        )
        ctx = _common_context(site_cfg, base_url)
        ctx.update(
            {
                "page_title": html.escape(f"{post.title} · {site_cfg['title']}"),
                "page_description": html.escape(post.description or site_cfg.get("description") or ""),
                "content": article,
                "extra_head": _head_extras(base_url, body, post.body),
                "body_class": "page-post",
                "progress_bar": '<div class="reading-progress" aria-hidden="true"><span></span></div>',
            }
        )
        out = site_dir / post.out_name
        out.write_text(render_template(base_tpl, ctx), encoding="utf-8")

    # Pages
    for page in pages:
        body, headings, toc = render_markdown(
            page.body, base_url=base_url, root=root, media_prefix="/media", **md_opts
        )
        search_entries.append(_search_entry(page, body, headings, base_url))
        article = render_template(
            page_tpl,
            {
                "title": html.escape(page.title),
                "content": body,
                "toc": toc,
                "has_toc": "has-toc" if toc else "no-toc",
            },
        )
        current = f"/{page.slug}.html"
        ctx = _common_context(site_cfg, base_url, current)
        ctx.update(
            {
                "page_title": html.escape(f"{page.title} · {site_cfg['title']}"),
                "page_description": html.escape(
                    page.description or site_cfg.get("description") or ""
                ),
                "content": article,
                "extra_head": _head_extras(base_url, body, page.body),
                "body_class": "page-page",
            }
        )
        (site_dir / page.out_name).write_text(
            render_template(base_tpl, ctx), encoding="utf-8"
        )

    # Tags, popular, index
    tag_map: dict[str, list] = {}
    tag_names: dict[str, str] = {}
    for post in posts:
        for t in tags_of(post):
            key = tag_slug(t)
            tag_names.setdefault(key, t)
            tag_map.setdefault(key, []).append(post)
    counts = {tag_names[k]: len(v) for k, v in tag_map.items()}
    ordered_tags = sorted(tag_map, key=lambda k: (-len(tag_map[k]), tag_names[k].lower()))

    def write_page(out_name: str, content: str, title: str, desc: str, nav: str, body_class: str) -> None:
        ctx = _common_context(site_cfg, base_url, nav)
        ctx.update(
            {
                "page_title": html.escape(title if title == site_cfg["title"] else f"{title} · {site_cfg['title']}"),
                "page_description": html.escape(desc),
                "content": content,
                "extra_head": "",
                "body_class": body_class,
            }
        )
        dest = site_dir / out_name
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(render_template(base_tpl, ctx), encoding="utf-8")

    collection_tpl = load_template(theme_dir, "collection.html")
    home_link = f'<a href="{urljoin(base_url, "/")}">Home</a>'
    tags_url = urljoin(base_url, "/tags/")

    # Tag index and one page per tag
    cloud = _tag_list_html(ordered_tags, tag_names, tag_map, base_url)
    write_page(
        "tags/index.html",
        render_template(
            collection_tpl,
            {
                "crumbs": home_link,
                "title": "Tags",
                "intro": f"{len(ordered_tags)} topics across {len(posts)} posts.",
                "body": f'<ul class="tag-index">{cloud}</ul>',
            },
        ),
        "Tags",
        "Browse posts by topic.",
        "/tags/",
        "page-tags",
    )
    for key in ordered_tags:
        name = tag_names[key]
        n = len(tag_map[key])
        write_page(
            f"tags/{key}.html",
            render_template(
                collection_tpl,
                {
                    "crumbs": f'{home_link} <span aria-hidden="true">/</span> <a href="{tags_url}">Tags</a>',
                    "title": html.escape(name),
                    "intro": f"{n} post{'s' if n != 1 else ''} tagged {html.escape(name)}.",
                    "body": post_list_html(tag_map[key], base_url, minutes),
                },
            ),
            f"Tagged {name}",
            f"Posts tagged {name}.",
            "/tags/",
            "page-tag",
        )

    # Popular
    popular = popular_posts(posts, [str(x) for x in site_cfg.get("popular") or []])
    popular_url = urljoin(base_url, "/popular.html")
    if popular:
        pop_body = post_list_html(popular, base_url, minutes)
    else:
        pop_body = '<p class="empty">No posts are marked popular yet.</p>'
    write_page(
        "popular.html",
        render_template(
            collection_tpl,
            {
                "crumbs": home_link,
                "title": "Popular",
                "intro": "Posts picked by hand. This site has no analytics, so the list comes from the popular setting in config/site.yaml and from popular: true in post front matter.",
                "body": pop_body,
            },
        ),
        "Popular",
        "Hand-picked popular posts.",
        "/popular.html",
        "page-popular",
    )

    # Index
    listing = post_list_html(posts, base_url, minutes)
    patreon_item = (site_cfg.get("social") or {}).get("patreon") or {}
    patreon_block = ""
    if patreon_item.get("url"):
        note = (
            '<span class="side-note">Placeholder link. Set <code>social.patreon</code> in <code>config/site.yaml</code>.</span>'
            if patreon_item.get("placeholder")
            else ""
        )
        patreon_block = patreon_link_html(site_cfg, "patreon-button") + note
    pop_cards = "".join(
        f'<li><a href="{html.escape(urljoin(base_url, "/posts/" + p.slug + ".html"))}">'
        f'<span class="pop-title">{html.escape(p.title)}</span>'
        f'<span class="pop-meta">{minutes.get(p.slug, 1)} min read'
        + (f" · {html.escape(tags_of(p)[0])}" if tags_of(p) else "")
        + "</span></a></li>"
        for p in popular[:3]
    )
    index_body = render_template(
        index_tpl,
        {
            "site_title": html.escape(str(site_cfg["title"])),
            "site_description": html.escape(str(site_cfg.get("description") or "")),
            "post_list": listing,
            "patreon_block": patreon_block,
            "popular_list": f'<ul class="popular-row">{pop_cards}</ul>' if pop_cards else '<p class="empty">Nothing marked yet.</p>',
            "popular_url": popular_url,
            "tags_url": tags_url,
            "tag_cloud": f'<ul class="tag-list">{_tag_list_html(ordered_tags[:14], tag_names, tag_map, base_url, chip=True)}</ul>',
            "feed_url": urljoin(base_url, "/feed.xml"),
        },
    )
    write_page(
        "index.html",
        index_body,
        str(site_cfg["title"]),
        str(site_cfg.get("description") or ""),
        "/",
        "page-index",
    )

    # Search index (fetched on first use by js/search.js)
    (site_dir / "search-index.json").write_text(
        json.dumps(search_entries, ensure_ascii=False, separators=(",", ":")), encoding="utf-8"
    )

    # 404
    nf_body = render_template(
        not_found_tpl, {"home_url": urljoin(base_url, "/")}
    )
    ctx = _common_context(site_cfg, base_url)
    ctx.update(
        {
            "page_title": html.escape(f"Not found · {site_cfg['title']}"),
            "page_description": "Page not found.",
            "content": nf_body,
            "extra_head": "",
            "body_class": "page-404",
        }
    )
    (site_dir / "404.html").write_text(
        render_template(base_tpl, ctx), encoding="utf-8"
    )

    # RSS
    _write_feed(site_dir, site_cfg, posts, base_url)

    return site_dir


_KATEX_HEAD = """<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/katex@0.16.11/dist/katex.min.css">
  <script defer src="https://cdn.jsdelivr.net/npm/katex@0.16.11/dist/katex.min.js"></script>
  <script defer src="https://cdn.jsdelivr.net/npm/katex@0.16.11/dist/contrib/auto-render.min.js" onload="window.__renderMath && window.__renderMath()"></script>"""


def _write_feed(site_dir: Path, site: dict, posts: list, base_url: str) -> None:
    # Absolute-ish links: if base_url is empty, use relative path as-is in link tags.
    # For RSS, prefer a full site URL when possible; without one, emit path links.
    channel_link = urljoin(base_url, "/") or "/"
    items = []
    for p in posts:
        link = urljoin(base_url, f"/posts/{p.slug}.html")
        items.append(
            f"""    <item>
      <title>{html.escape(p.title)}</title>
      <link>{html.escape(link)}</link>
      <guid isPermaLink="false">{html.escape(p.slug)}</guid>
      <pubDate>{rfc822(p.date)}</pubDate>
      <description>{html.escape(p.description or "")}</description>
    </item>"""
        )
    feed = f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <title>{html.escape(str(site["title"]))}</title>
    <link>{html.escape(channel_link)}</link>
    <description>{html.escape(str(site.get("description") or ""))}</description>
    <language>{html.escape(str(site.get("language") or "en"))}</language>
{chr(10).join(items)}
  </channel>
</rss>
"""
    (site_dir / "feed.xml").write_text(feed, encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build the static blog into site/")
    parser.add_argument(
        "--drafts",
        action="store_true",
        help="Include posts marked draft: true",
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=None,
        help="Project root (defaults to the ssg repo root)",
    )
    args = parser.parse_args(argv)
    root = args.root.resolve() if args.root else ROOT
    try:
        site_dir = build_site(root, include_drafts=args.drafts)
    except Exception as exc:
        print(f"build failed: {exc}", file=sys.stderr)
        raise
    print(f"Built {site_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
