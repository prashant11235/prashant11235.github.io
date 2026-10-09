"""Orchestrate a full site build."""

from __future__ import annotations

import argparse
import html
import sys
from pathlib import Path

from .assets import (
    clean_site,
    copy_base_css,
    copy_media,
    copy_static,
    write_nojekyll,
    write_tokens_css,
)
from .collect import collect_pages, collect_posts
from .config import ROOT, load_site_config, load_theme, urljoin
from .markdown import pygments_css, render_markdown
from .render import (
    format_date,
    format_date_iso,
    load_template,
    nav_html,
    post_list_html,
    render_template,
    rfc822,
    social_html,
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
        "css_pygments": urljoin(base_url, "/css/pygments.css"),
        "nav_links": nav_html(site.get("nav") or [], base_url, current_nav),
        "social_links": social_html(site.get("social") or [], base_url),
        "footer_text": html.escape(str(site["title"])),
    }


def build_site(root: Path | None = None, *, include_drafts: bool = False) -> Path:
    root = root or ROOT
    site_cfg = load_site_config(root)
    theme = load_theme(root)
    base_url = site_cfg["base_url"]
    site_dir = root / "site"
    theme_dir = root / "theme"

    clean_site(site_dir)
    write_nojekyll(site_dir)
    write_tokens_css(site_dir, theme)
    copy_base_css(root, site_dir)
    (site_dir / "css" / "pygments.css").write_text(pygments_css(), encoding="utf-8")
    copy_static(root, site_dir)
    copy_media(root, site_dir)

    posts = collect_posts(root / "content", include_drafts=include_drafts)
    pages = collect_pages(root / "content")

    base_tpl = load_template(theme_dir, "base.html")
    post_tpl = load_template(theme_dir, "post.html")
    page_tpl = load_template(theme_dir, "page.html")
    index_tpl = load_template(theme_dir, "index.html")
    not_found_tpl = load_template(theme_dir, "404.html")

    # Posts
    (site_dir / "posts").mkdir(parents=True, exist_ok=True)
    for post in posts:
        body, headings, toc = render_markdown(
            post.body, base_url=base_url, root=root, media_prefix="/media"
        )
        author = post.author or site_cfg.get("author") or ""
        article = render_template(
            post_tpl,
            {
                "title": html.escape(post.title),
                "subtitle": html.escape(post.subtitle) if post.subtitle else "",
                "subtitle_block": (
                    f'<p class="subtitle">{html.escape(post.subtitle)}</p>'
                    if post.subtitle
                    else ""
                ),
                "description": html.escape(post.description),
                "description_block": (
                    f'<p class="lead">{html.escape(post.description)}</p>'
                    if post.description
                    else ""
                ),
                "author": html.escape(str(author)),
                "date_display": format_date(post.date),
                "date_iso": format_date_iso(post.date),
                "content": body,
                "toc": toc,
                "has_toc": "has-toc" if toc else "no-toc",
            },
        )
        ctx = _common_context(site_cfg, base_url)
        ctx.update(
            {
                "page_title": html.escape(f"{post.title} · {site_cfg['title']}"),
                "page_description": html.escape(post.description or site_cfg.get("description") or ""),
                "content": article,
                "extra_head": "",
                "body_class": "page-post",
            }
        )
        # Include KaTeX + Mermaid on every post page (cheap, sample uses them)
        ctx["extra_head"] = _math_mermaid_head()
        out = site_dir / post.out_name
        out.write_text(render_template(base_tpl, ctx), encoding="utf-8")

    # Pages
    for page in pages:
        body, headings, toc = render_markdown(
            page.body, base_url=base_url, root=root, media_prefix="/media"
        )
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
                "extra_head": _math_mermaid_head(),
                "body_class": "page-page",
            }
        )
        (site_dir / page.out_name).write_text(
            render_template(base_tpl, ctx), encoding="utf-8"
        )

    # Index
    listing = post_list_html(posts, base_url)
    index_body = render_template(
        index_tpl,
        {
            "site_title": html.escape(str(site_cfg["title"])),
            "site_description": html.escape(str(site_cfg.get("description") or "")),
            "post_list": listing,
        },
    )
    ctx = _common_context(site_cfg, base_url, "/")
    ctx.update(
        {
            "page_title": html.escape(str(site_cfg["title"])),
            "page_description": html.escape(str(site_cfg.get("description") or "")),
            "content": index_body,
            "extra_head": "",
            "body_class": "page-index",
        }
    )
    (site_dir / "index.html").write_text(
        render_template(base_tpl, ctx), encoding="utf-8"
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

    # Also keep a generated tokens.css under theme/css for inspection (optional)
    tokens_src = root / "theme" / "css" / "tokens.css"
    tokens_src.write_text(
        (site_dir / "css" / "tokens.css").read_text(encoding="utf-8"),
        encoding="utf-8",
    )

    return site_dir


def _math_mermaid_head() -> str:
    return """
<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/katex@0.16.11/dist/katex.min.css">
<script defer src="https://cdn.jsdelivr.net/npm/katex@0.16.11/dist/katex.min.js"></script>
<script defer src="https://cdn.jsdelivr.net/npm/katex@0.16.11/dist/contrib/auto-render.min.js"></script>
<script>
  document.addEventListener("DOMContentLoaded", function () {
    if (window.renderMathInElement) {
      renderMathInElement(document.body, {
        delimiters: [
          {left: "$$", right: "$$", display: true},
          {left: "\\[", right: "\\]", display: true},
          {left: "$", right: "$", display: false},
          {left: "\\(", right: "\\)", display: false}
        ],
        throwOnError: false
      });
    }
  });
</script>
<script type="module">
  import mermaid from "https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.esm.min.mjs";
  mermaid.initialize({ startOnLoad: true, theme: "neutral" });
</script>
""".strip()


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
