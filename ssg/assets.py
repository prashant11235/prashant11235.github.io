"""Copy static files, media, embeds; emit generated CSS tokens."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any


def clean_site(site_dir: Path) -> None:
    if site_dir.exists():
        shutil.rmtree(site_dir)
    site_dir.mkdir(parents=True, exist_ok=True)


def copy_tree(src: Path, dest: Path) -> None:
    if not src.exists():
        return
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(src, dest)


def copy_static(root: Path, site_dir: Path) -> None:
    static = root / "static"
    if not static.is_dir():
        return
    for item in static.iterdir():
        dest = site_dir / item.name
        if item.is_dir():
            copy_tree(item, dest)
        else:
            shutil.copy2(item, dest)


def copy_media(root: Path, site_dir: Path) -> None:
    media = root / "content" / "media"
    if media.is_dir():
        copy_tree(media, site_dir / "media")


def write_nojekyll(site_dir: Path) -> None:
    (site_dir / ".nojekyll").write_text("", encoding="utf-8")


def theme_to_css_vars(theme: dict[str, Any]) -> str:
    """Map theme.yaml keys to --token CSS custom properties."""
    mapping = {
        "font_body": "--font-body",
        "font_mono": "--font-mono",
        "font_size_root": "--font-size-root",
        "font_weight_normal": "--font-weight-normal",
        "font_weight_bold": "--font-weight-bold",
        "line_height": "--line-height",
        "color_bg": "--color-bg",
        "color_text": "--color-text",
        "color_muted": "--color-muted",
        "color_link": "--color-link",
        "color_border": "--color-border",
        "color_nav_bg": "--color-nav-bg",
        "color_nav_text": "--color-nav-text",
        "color_nav_muted": "--color-nav-muted",
        "color_code_bg": "--color-code-bg",
        "color_code_inline_bg": "--color-code-inline-bg",
        "color_callout_note_border": "--color-callout-note-border",
        "color_callout_note_bg": "--color-callout-note-bg",
        "color_callout_important_border": "--color-callout-important-border",
        "color_callout_important_bg": "--color-callout-important-bg",
        "color_callout_warning_border": "--color-callout-warning-border",
        "color_callout_warning_bg": "--color-callout-warning-bg",
        "content_width": "--content-width",
        "toc_width": "--toc-width",
        "page_padding": "--page-padding",
        "nav_height": "--nav-height",
        "max_page_width": "--max-page-width",
    }
    lines = [
        "/* Generated from theme/theme.yaml — do not edit by hand. */",
        ":root {",
    ]
    for key, var in mapping.items():
        if key in theme:
            lines.append(f"  {var}: {theme[key]};")
    lines.append("}")
    lines.append("")
    return "\n".join(lines)


def write_tokens_css(site_dir: Path, theme: dict[str, Any]) -> None:
    css_dir = site_dir / "css"
    css_dir.mkdir(parents=True, exist_ok=True)
    (css_dir / "tokens.css").write_text(theme_to_css_vars(theme), encoding="utf-8")


def copy_base_css(root: Path, site_dir: Path) -> None:
    src = root / "theme" / "css" / "base.css"
    dest_dir = site_dir / "css"
    dest_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dest_dir / "base.css")
