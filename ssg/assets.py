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


_SHARED_TOKENS = {
    "font_body": "--font-body",
    "font_ui": "--font-ui",
    "font_mono": "--font-mono",
    "font_size_root": "--font-size-root",
    "font_size_body": "--font-size-body",
    "font_weight_normal": "--font-weight-normal",
    "font_weight_bold": "--font-weight-bold",
    "line_height": "--line-height",
    "content_width": "--content-width",
    "toc_width": "--toc-width",
    "page_padding": "--page-padding",
    "nav_height": "--nav-height",
    "max_page_width": "--max-page-width",
}


def _color_lines(colors: dict[str, Any], indent: str) -> list[str]:
    return [
        f"{indent}--color-{key.replace('_', '-')}: {value};"
        for key, value in colors.items()
    ]


def theme_to_css_vars(theme: dict[str, Any]) -> str:
    """Map theme.yaml to CSS custom properties.

    Light colors go on :root. Dark colors are emitted twice: once for an explicit
    data-theme="dark" and once for the system preference, which applies only when
    the visitor has not chosen a theme (no data-theme attribute), so a page without
    JavaScript still follows prefers-color-scheme.
    """
    lines = ["/* Generated from theme/theme.yaml. Do not edit by hand. */", ":root {"]
    for key, var in _SHARED_TOKENS.items():
        if key in theme:
            lines.append(f"  {var}: {theme[key]};")
    lines.extend(_color_lines(theme.get("colors") or {}, "  "))
    lines.append("  color-scheme: light;")
    lines.append("}")
    dark = theme.get("colors_dark") or {}
    if dark:
        lines.append("")
        lines.append('@media (prefers-color-scheme: dark) {')
        lines.append("  :root:not([data-theme]) {")
        lines.extend(_color_lines(dark, "    "))
        lines.append("    color-scheme: dark;")
        lines.append("  }")
        lines.append("}")
        lines.append("")
        lines.append(':root[data-theme="dark"] {')
        lines.extend(_color_lines(dark, "  "))
        lines.append("  color-scheme: dark;")
        lines.append("}")
    lines.append("")
    return "\n".join(lines)


def write_tokens_css(site_dir: Path, theme: dict[str, Any]) -> None:
    css_dir = site_dir / "css"
    css_dir.mkdir(parents=True, exist_ok=True)
    (css_dir / "tokens.css").write_text(theme_to_css_vars(theme), encoding="utf-8")


def copy_base_css(root: Path, site_dir: Path) -> None:
    src_dir = root / "theme" / "css"
    dest_dir = site_dir / "css"
    dest_dir.mkdir(parents=True, exist_ok=True)
    for src in sorted(src_dir.glob("*.css")):
        shutil.copy2(src, dest_dir / src.name)


def copy_theme_js(root: Path, site_dir: Path) -> None:
    src_dir = root / "theme" / "js"
    if not src_dir.is_dir():
        return
    dest_dir = site_dir / "js"
    dest_dir.mkdir(parents=True, exist_ok=True)
    for src in sorted(src_dir.glob("*.js")):
        shutil.copy2(src, dest_dir / src.name)
