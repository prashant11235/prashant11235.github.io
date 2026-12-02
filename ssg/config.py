"""Load site config and theme tokens from YAML."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent


def load_yaml(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}
    if not isinstance(data, dict):
        raise ValueError(f"Expected a mapping in {path}")
    return data


def load_site_config(root: Path | None = None) -> dict[str, Any]:
    root = root or ROOT
    cfg = load_yaml(root / "config" / "site.yaml")
    cfg.setdefault("title", "Notes")
    cfg.setdefault("description", "")
    cfg.setdefault("author", "Your Name")
    cfg.setdefault("language", "en")
    cfg.setdefault("base_url", "")
    cfg.setdefault("nav", [])
    cfg.setdefault("social", [])
    cfg.setdefault("popular", [])
    cfg["social"] = normalize_social(cfg["social"], cfg.get("patreon"))
    # Normalize base_url: empty or "/repo", never trailing slash (except empty).
    base = str(cfg["base_url"] or "").rstrip("/")
    cfg["base_url"] = base
    return cfg


def load_theme(root: Path | None = None) -> dict[str, Any]:
    root = root or ROOT
    return load_yaml(root / "theme" / "theme.yaml")


def urljoin(base_url: str, path: str) -> str:
    """Join base_url with a site-absolute or relative path.

    Paths starting with http(s):// or mailto: are returned unchanged.
    Site paths should start with / ; the base_url prefix is applied.
    """
    if not path:
        return base_url or "/"
    if path.startswith(("http://", "https://", "mailto:", "//")):
        return path
    if not path.startswith("/"):
        path = "/" + path
    return f"{base_url}{path}"


SOCIAL_TITLES = {"linkedin": "LinkedIn", "github": "GitHub", "patreon": "Patreon", "rss": "RSS"}


def normalize_social(raw: Any, legacy_patreon: Any = None) -> dict[str, dict[str, Any]]:
    """Turn the social setting into {key: {title, url, placeholder}}.

    Accepts the mapping form (social.linkedin: url or {url, placeholder}) and the
    older list form ([{title, href, icon}]). A top-level patreon: setting is also read.
    """
    out: dict[str, dict[str, Any]] = {}
    if isinstance(raw, list):
        for item in raw:
            key = str(item.get("icon") or item.get("title") or "").lower()
            if key:
                out[key] = {"url": str(item.get("href") or ""), "placeholder": False}
    elif isinstance(raw, dict):
        for key, val in raw.items():
            if isinstance(val, dict):
                out[str(key).lower()] = {
                    "url": str(val.get("url") or ""),
                    "placeholder": bool(val.get("placeholder")),
                }
            elif val:
                out[str(key).lower()] = {"url": str(val), "placeholder": False}
    if isinstance(legacy_patreon, dict) and legacy_patreon.get("url") and "patreon" not in out:
        out["patreon"] = {
            "url": str(legacy_patreon["url"]),
            "placeholder": bool(legacy_patreon.get("placeholder")),
        }
    for key, item in out.items():
        item["key"] = key
        item["title"] = SOCIAL_TITLES.get(key, key.capitalize())
        if "REPLACE-ME" in item["url"]:
            item["placeholder"] = True
    return out
