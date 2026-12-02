"""Markdown to HTML with callouts, mermaid, embeds, math protection, figures."""

from __future__ import annotations

import html
import re
from fnmatch import fnmatch
from pathlib import Path
from typing import Any, Callable

import markdown as md_lib
import yaml
from pygments import highlight
from pygments.formatters import HtmlFormatter
from pygments.lexers import get_lexer_by_name, guess_lexer
from pygments.util import ClassNotFound

from .config import urljoin

# Placeholders that survive markdown processing.
_PH = "SSGPH{n}X"


def slugify(text: str) -> str:
    text = text.lower().strip()
    text = re.sub(r"<[^>]+>", "", text)
    text = re.sub(r"[^\w\s-]", "", text, flags=re.UNICODE)
    text = re.sub(r"[\s_]+", "-", text)
    text = re.sub(r"-+", "-", text).strip("-")
    return text or "section"


def _extract_fenced_blocks(source: str) -> tuple[str, list[tuple[str, str, str]]]:
    """Replace special fences with placeholders. Returns (text, blocks).

    Each block is (kind, info, body) where kind is callout|mermaid|embed|code.
    """
    blocks: list[tuple[str, str, str]] = []
    pattern = re.compile(
        r"^```([^\n]*)\n(.*?)^```[ \t]*\n?",
        re.MULTILINE | re.DOTALL,
    )

    def repl(match: re.Match[str]) -> str:
        info = match.group(1).strip()
        body = match.group(2)
        # Normalize trailing newline handling: body may end with \n
        if body.endswith("\n"):
            body = body[:-1]
        lang = info.split()[0].lower() if info else ""
        if lang == "callout":
            kind = "callout"
        elif lang == "mermaid":
            kind = "mermaid"
        elif lang == "embed":
            kind = "embed"
        else:
            kind = "code"
        idx = len(blocks)
        blocks.append((kind, info, body))
        return f"\n\n{_PH.format(n=idx)}\n\n"

    return pattern.sub(repl, source), blocks


def _protect_math(source: str) -> tuple[str, list[str]]:
    """Pull math out so markdown does not eat backslashes."""
    chunks: list[str] = []

    def store(text: str) -> str:
        idx = len(chunks)
        chunks.append(text)
        return f"SSGMATH{idx}X"

    # Display $$...$$
    def repl_display(m: re.Match[str]) -> str:
        return store(m.group(0))

    source = re.sub(r"\$\$(.+?)\$\$", repl_display, source, flags=re.DOTALL)

    # Display \[...\]
    source = re.sub(r"\\\[(.+?)\\\]", repl_display, source, flags=re.DOTALL)

    # Inline \(...\)
    source = re.sub(r"\\\((.+?)\\\)", repl_display, source, flags=re.DOTALL)

    # Escaped dollars become a literal dollar placeholder
    source = source.replace("\\$", "SSGDOLLARX")

    # Inline $...$ — no leading/trailing whitespace inside; single line preferred
    def repl_inline(m: re.Match[str]) -> str:
        return store(m.group(0))

    source = re.sub(
        r"(?<![\\$])\$(?!\$)([^\s$](?:[^$\n]*?[^\s$])?)\$(?!\$)",
        repl_inline,
        source,
    )

    return source, chunks


def _restore_math(html_text: str, chunks: list[str]) -> str:
    html_text = html_text.replace("SSGDOLLARX", "$")
    for i, chunk in enumerate(chunks):
        html_text = html_text.replace(f"SSGMATH{i}X", chunk)
    return html_text


def _highlight_code(code: str, info: str) -> str:
    lang = info.split()[0] if info else ""
    lexer = None
    if lang:
        try:
            lexer = get_lexer_by_name(lang)
        except ClassNotFound:
            lexer = None
    label = f' data-lang="{html.escape(lang.lower())}"' if lang else ""
    shown = html.escape(lang.lower()) if lang else "text"
    bar = (
        f'<div class="code-bar"><span class="code-lang">{shown}</span>'
        '<button class="code-copy" type="button" aria-label="Copy code to clipboard">Copy</button></div>'
    )
    if lexer is None:
        escaped = html.escape(code)
        inner = f'<div class="highlight"><pre tabindex="0"><code>{escaped}</code></pre></div>'
    else:
        formatter = HtmlFormatter(cssclass="highlight", nowrap=False)
        inner = highlight(code, lexer, formatter).replace("<pre>", '<pre tabindex="0">', 1)
    return f'<div class="code-block"{label}>{bar}{inner}</div>\n'


def _parse_callout(info: str, body: str) -> str:
    # info like "callout note" or "callout important A title"
    parts = info.split(None, 2)  # callout, kind, optional title
    kind = (parts[1] if len(parts) > 1 else "note").lower()
    title = parts[2] if len(parts) > 2 else kind.capitalize()
    if kind not in {"note", "important", "warning"}:
        raise ValueError(
            f"Unknown callout kind {kind!r}. Use note, important, or warning."
        )
    # Render body as markdown (nested, simple)
    inner = md_lib.markdown(
        body,
        extensions=["extra", "sane_lists", "smarty"],
    )
    return (
        f'<aside class="callout callout-{html.escape(kind)}" role="note">'
        f'<div class="callout-title">{html.escape(title)}</div>'
        f'<div class="callout-body">{inner}</div>'
        f"</aside>\n"
    )


def _render_mermaid(body: str) -> str:
    return f'<pre class="mermaid">{html.escape(body)}</pre>\n'


def _render_embed_three(spec: dict[str, Any], base_url: str) -> str:
    src = spec.get("src")
    if not src:
        raise ValueError("embed type three requires src")
    height = int(spec.get("height") or 420)
    title = str(spec.get("title") or "Embedded scene")
    href = urljoin(base_url, "/" + str(src).lstrip("/"))
    caption = (
        f'<div class="embed-caption"><span class="embed-kind">Interactive</span> '
        f"{html.escape(title)}</div>"
    )
    return (
        f'<figure class="embed embed-three">'
        f'<iframe src="{html.escape(href)}" title="{html.escape(title)}" '
        f'height="{height}" loading="lazy" data-embed></iframe>'
        f"{caption}</figure>\n"
    )


def _render_embed_svg(
    spec: dict[str, Any],
    base_url: str,
    *,
    root: Path,
) -> str:
    src = spec.get("src")
    if not src:
        raise ValueError("embed type svg requires src")
    src_path = str(src).lstrip("/")
    candidates = [
        root / "static" / src_path,
        root / "content" / "media" / Path(src_path).name,
        root / "static" / "embeds" / src_path,
        root / src_path,
    ]
    # Also allow paths like media/foo.svg relative to content
    candidates.append(root / "content" / src_path)

    found: Path | None = None
    for c in candidates:
        if c.is_file():
            found = c
            break
    if found is None:
        raise FileNotFoundError(
            f"SVG embed not found for src={src!r}. Looked in static/ and content/media/."
        )
    svg_text = found.read_text(encoding="utf-8").strip()
    # Strip XML declaration for inline use
    svg_text = re.sub(r"<\?xml[^?]*\?>\s*", "", svg_text)
    title = str(spec.get("title") or "")
    title_html = (
        f'<div class="embed-title">{html.escape(title)}</div>' if title else ""
    )
    return f'<div class="embed embed-svg">{title_html}{svg_text}</div>\n'


EMBED_RENDERERS: dict[str, Callable[..., str]] = {
    "three": lambda spec, base_url, root: _render_embed_three(spec, base_url),
    # Any self-contained page under static/ (SVG, canvas, Three.js) is embedded the same way.
    "iframe": lambda spec, base_url, root: _render_embed_three(spec, base_url),
    "svg": lambda spec, base_url, root: _render_embed_svg(spec, base_url, root=root),
}


def _render_embed(body: str, base_url: str, root: Path) -> str:
    spec = yaml.safe_load(body) or {}
    if not isinstance(spec, dict):
        raise ValueError("embed fence body must be a YAML mapping")
    etype = str(spec.get("type") or "").lower()
    if etype not in EMBED_RENDERERS:
        known = ", ".join(sorted(EMBED_RENDERERS))
        raise ValueError(
            f"Unknown embed type {etype!r}. Known types: {known}. "
            "Add a renderer in ssg/markdown.py EMBED_RENDERERS."
        )
    return EMBED_RENDERERS[etype](spec, base_url, root)


def _restore_blocks(
    html_text: str,
    blocks: list[tuple[str, str, str]],
    base_url: str,
    root: Path,
) -> str:
    for i, (kind, info, body) in enumerate(blocks):
        ph = _PH.format(n=i)
        if kind == "callout":
            replacement = _parse_callout(info, body)
        elif kind == "mermaid":
            replacement = _render_mermaid(body)
        elif kind == "embed":
            replacement = _render_embed(body, base_url, root)
        else:
            replacement = _highlight_code(body, info)
        # Placeholders may sit inside <p>...</p> from markdown
        html_text = re.sub(
            rf"(?:<p>\s*)?{re.escape(ph)}(?:\s*</p>)?",
            replacement,
            html_text,
            count=1,
        )
    return html_text


def _wrap_tables(html_text: str) -> str:
    """Let wide tables scroll sideways inside the column, keyboard-reachable."""
    return re.sub(
        r"<table\b(.*?)</table>",
        lambda m: (
            '<div class="table-wrap" role="region" aria-label="Table" tabindex="0">'
            f"<table{m.group(1)}</table></div>"
        ),
        html_text,
        flags=re.DOTALL,
    )


def _wrap_figures(html_text: str) -> str:
    """Turn consecutive img + Figure: caption paragraph into <figure>."""
    counter = 0

    # Pattern: <p><img ...></p> optionally whitespace then <p>Figure: ...</p>
    pattern = re.compile(
        r"<p>\s*(<img\b[^>]*>)\s*</p>\s*"
        r"<p>\s*Figure:\s*(.*?)\s*</p>",
        re.IGNORECASE | re.DOTALL,
    )

    def repl(m: re.Match[str]) -> str:
        nonlocal counter
        counter += 1
        img = m.group(1)
        caption = m.group(2).strip()
        return (
            f"<figure>{img}"
            f"<figcaption>Figure {counter}: {caption}</figcaption>"
            f"</figure>"
        )

    return pattern.sub(repl, html_text)


def _image_size(path: Path) -> tuple[int, int] | None:
    """Intrinsic size of a local PNG or SVG, to reserve space and avoid layout shift."""
    try:
        if path.suffix.lower() == ".png":
            head = path.read_bytes()[:32]
            if head[:8] == b"\x89PNG\r\n\x1a\n":
                return int.from_bytes(head[16:20], "big"), int.from_bytes(head[20:24], "big")
        elif path.suffix.lower() == ".svg":
            text = path.read_text(encoding="utf-8")[:2000]
            m = re.search(r'viewBox="\s*[-\d.]+[ ,]+[-\d.]+[ ,]+([\d.]+)[ ,]+([\d.]+)"', text)
            if m:
                return round(float(m.group(1))), round(float(m.group(2)))
    except (OSError, ValueError):
        pass
    return None


def _rewrite_img_srcs(
    html_text: str,
    base_url: str,
    media_prefix: str,
    *,
    root: Path | None = None,
    dark_invert: list[str] | None = None,
    dark_keep: list[str] | None = None,
) -> str:
    """Rewrite relative image src attributes to use base_url + media path.

    Also adds lazy loading, intrinsic width/height, and a dark-invert class for
    line-art images whose white background would glare in the dark theme.
    """
    root = root or Path(".")
    dark_invert = dark_invert or []
    dark_keep = dark_keep or []

    def repl(m: re.Match[str]) -> str:
        prefix = m.group(1)
        src = m.group(2)
        suffix = m.group(3)
        if src.startswith(("http://", "https://", "//", "data:")):
            return m.group(0)
        # Paths like media/foo.svg or ../media/foo.svg or just foo.svg
        name = Path(src).name
        rel = None
        # If already looks like /media/ or media/
        if "media/" in src.replace("\\", "/"):
            # Keep the media/... tail
            tail = src[src.replace("\\", "/").find("media/") :]
            rel = tail.lstrip("/")
            new_src = urljoin(base_url, "/" + rel)
        elif src.startswith("/"):
            new_src = urljoin(base_url, src)
        else:
            rel = f"{media_prefix.strip('/')}/{name}"
            new_src = urljoin(base_url, f"{media_prefix}/{name}")
        extra = ' loading="lazy" decoding="async"'
        if rel:
            local = root / "content" / rel
            size = _image_size(local)
            if size:
                extra += f' width="{size[0]}" height="{size[1]}"'
            if any(fnmatch(rel, g) for g in dark_invert) and not any(
                fnmatch(rel, g) for g in dark_keep
            ):
                extra += ' class="dark-invert"'
        return f"{prefix}{new_src}{suffix}{extra}"

    return re.sub(r'(<img\b[^>]*\bsrc=")([^"]+)(")', repl, html_text)


def add_heading_ids_and_toc(html_text: str) -> tuple[str, list[dict[str, Any]], str]:
    """Add id attributes to h2/h3 and build numbered TOC HTML."""
    headings: list[dict[str, Any]] = []
    used: dict[str, int] = {}
    h2_n = 0
    h3_n = 0

    def repl(m: re.Match[str]) -> str:
        nonlocal h2_n, h3_n
        tag = m.group(1).lower()
        attrs = m.group(2) or ""
        inner = m.group(3)
        plain = re.sub(r"<[^>]+>", "", inner).strip()
        base = slugify(plain)
        n = used.get(base, 0)
        used[base] = n + 1
        hid = base if n == 0 else f"{base}-{n}"

        if tag == "h2":
            h2_n += 1
            h3_n = 0
            number = str(h2_n)
        else:
            if h2_n == 0:
                h2_n = 1
            h3_n += 1
            number = f"{h2_n}.{h3_n}"

        headings.append(
            {"level": tag, "id": hid, "text": html.unescape(plain), "number": number}
        )
        # Drop any existing id; keep other attrs; always emit a clean id.
        other = re.sub(r'\s*id="[^"]*"', '', attrs or "")
        other = other.strip()
        attr_str = f' id="{hid}"' + (f" {other}" if other else "")
        label = html.escape("Link to this section: " + html.unescape(plain), quote=True)
        anchor = f'<a class="anchor" href="#{hid}" aria-label="{label}">#</a>'
        num = f'<span class="header-section-number">{number}</span> '
        return f"<{tag}{attr_str}>{num}{inner}{anchor}</{tag}>"

    html_text = re.sub(
        r"<(h[23])(\s[^>]*)?>(.*?)</\1>",
        repl,
        html_text,
        flags=re.IGNORECASE | re.DOTALL,
    )

    if not headings:
        return html_text, headings, ""

    items = []
    for h in headings:
        cls = "toc-h2" if h["level"] == "h2" else "toc-h3"
        items.append(
            f'<li class="{cls}">'
            f'<a href="#{html.escape(h["id"])}">'
            f'<span class="toc-num">{html.escape(h["number"])}</span> '
            f'{html.escape(h["text"])}</a></li>'
        )
    # <details open> keeps the full list visible without JavaScript. site.js closes it
    # on narrow screens and keeps it open on wide ones.
    toc = (
        '<nav class="toc" aria-label="On this page">'
        '<details class="toc-details" open>'
        '<summary><span class="toc-summary-label">On this page</span>'
        '<span class="toc-current" aria-hidden="true"></span></summary>'
        f'<ol class="toc-list">{"".join(items)}</ol>'
        "</details>"
        "</nav>"
    )
    return html_text, headings, toc


def render_markdown(
    source: str,
    *,
    base_url: str = "",
    root: Path | None = None,
    media_prefix: str = "/media",
    dark_invert: list[str] | None = None,
    dark_keep: list[str] | None = None,
) -> tuple[str, list[dict[str, Any]], str]:
    """Convert markdown source to HTML.

    Returns (html, headings, toc_html).
    """
    root = root or Path(".")
    text, math_chunks = _protect_math(source)
    text, blocks = _extract_fenced_blocks(text)

    html_body = md_lib.markdown(
        text,
        extensions=[
            "extra",
            "sane_lists",
            "smarty",
        ],
    )

    html_body = _restore_blocks(html_body, blocks, base_url, root)
    html_body = _restore_math(html_body, math_chunks)
    html_body = _wrap_figures(html_body)
    html_body = _rewrite_img_srcs(
        html_body,
        base_url,
        media_prefix,
        root=root,
        dark_invert=dark_invert,
        dark_keep=dark_keep,
    )
    html_body = _wrap_tables(html_body)
    html_body, headings, toc = add_heading_ids_and_toc(html_body)
    return html_body, headings, toc


def pygments_css() -> str:
    return HtmlFormatter(style="default", cssclass="highlight").get_style_defs(
        ".highlight"
    )
