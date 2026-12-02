# Notes — a small static blog

A modular Python static-site generator for a GitHub Pages blog. Posts are markdown; the build emits HTML, CSS, an RSS feed, tag pages, a client-side search index and static embeds. The theme has a light and a dark mode, self-hosted fonts, and article navigation (outline, scrollspy, progress bar, prev/next).

## Quick start

```bash
cd ssg
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python build.py
python3 -m http.server -d site 8080
```

Open http://127.0.0.1:8080/

## Layout

| Path | Role |
|------|------|
| `content/posts/` | Dated markdown posts |
| `content/pages/` | Standalone pages (e.g. About) |
| `content/media/` | Images and figures |
| `config/site.yaml` | Title, author, nav, `base_url` |
| `theme/theme.yaml` | Fonts, light and dark colors, widths, image dark-mode rules |
| `static/` | Copied into the site root (embeds, favicon) |
| `site/` | Build output (gitignored) |

## Docs

See **[docs/PUBLISHING.md](docs/PUBLISHING.md)** for figures, Mermaid, LaTeX, theme-aware embeds, dark mode, tags, Popular, search, social placeholders, local preview, theme tokens, and publishing to GitHub Pages (user site and project site).

## License

Use and adapt freely for your own notes.
