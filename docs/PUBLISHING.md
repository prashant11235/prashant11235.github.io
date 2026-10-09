# Publishing guide

This guide walks from a markdown file (with images, Mermaid diagrams, and LaTeX) to a live GitHub Pages site. Commands assume you are in the `ssg` project root.

## 1. Folder map

| Path | Purpose |
|------|---------|
| `content/posts/` | Blog posts: `YYYY-MM-DD-slug.md` |
| `content/pages/` | Standalone pages such as About |
| `content/media/` | Images and SVG figures referenced by posts |
| `config/site.yaml` | Site title, author, nav, social links, `base_url` |
| `theme/theme.yaml` | Design tokens (fonts, colors, widths) |
| `theme/templates/` | HTML shells |
| `theme/css/base.css` | Layout CSS using CSS variables |
| `static/` | Files copied verbatim into `site/` (favicon, embeds) |
| `static/embeds/` | Self-contained widgets (e.g. Three.js scenes) |
| `ssg/` | Python package that builds the site |
| `build.py` | CLI entry point |
| `site/` | Generated output — do not edit by hand |
| `.github/workflows/pages.yml` | GitHub Actions deploy |

## 2. Install

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

On Windows PowerShell use `.venv\Scripts\Activate.ps1` instead of `source`. The project targets Python 3.10+.

## 3. Write a post

Create `content/posts/YYYY-MM-DD-slug.md` with YAML front matter:

```markdown
---
title: "Your title"
subtitle: "Optional lead line"
description: "One sentence for the index and RSS."
date: 2026-10-04
author: "Your Name"
draft: false
---

Body starts here.
```

Fields:

- `title` — required for a readable page.
- `subtitle` — optional line under the title.
- `description` — shown on the index and in the RSS item.
- `date` — `YYYY-MM-DD`; used for sorting (newest first).
- `author` — optional; falls back to `config/site.yaml`.
- `draft: true` — skipped by default; included only with `python build.py --drafts`.

Pages go in `content/pages/name.md` and become `site/name.html`.

## 4. Images and figure captions

1. Put the file in `content/media/` (for example `content/media/sample-figure.svg`).
2. In the post, write a markdown image on its own paragraph, then a following line that starts with `Figure:`:

```markdown
![Short alt text](media/sample-figure.svg)

Figure: A one-line caption in your own words.
```

3. The build wraps that pair as `<figure>…<figcaption>Figure N: …</figcaption></figure>`, numbering figures per post.
4. Paths are rewritten to `/media/…` (or `/repo/media/…` when `base_url` is set). GitHub Pages serves the file as a static asset — there is no image optimizer or CDN transform.

Absolute `https://…` image URLs are left unchanged.

## 5. Mermaid diagrams

Use a fenced block with language `mermaid`:

````markdown
```mermaid
flowchart LR
  A[Write] --> B[Build]
  B --> C[Publish]
```
````

The builder emits `<pre class="mermaid">…</pre>` and does **not** render the diagram at build time. Post pages load Mermaid from `cdn.jsdelivr.net` and call `mermaid.initialize` in the browser.

If you open the HTML file as `file://` without a network connection, or the CDN is blocked, you will see the raw diagram source as plain text inside a gray code-like block — that is the failure mode. Local preview with `python3 -m http.server` and an online connection is the normal path.

The theme is set to Mermaid’s `neutral` theme in the page script. To change it, edit the `mermaid.initialize({…})` call in `ssg/build.py` (`_math_mermaid_head`).

## 6. LaTeX (KaTeX)

Inline math uses single dollars: `$A = \pi r^{2}$`.

Display math uses double dollars:

```markdown
$$
\int_{0}^{1} x^{2}\,dx = \frac{1}{3}
$$
```

`\(...\)` and `\[...\]` are also accepted. The markdown step protects math spans so backslashes such as `\frac` and `\alpha` survive into the HTML for KaTeX. Pages load KaTeX CSS and JS from `cdn.jsdelivr.net` and run `renderMathInElement` on load.

**Currency dollar signs:** write `\$` when you mean a literal dollar (for example `\$5`). The builder turns `\$` into `$` in the output and will not treat it as a math delimiter. Avoid ambiguous patterns like `$5` paired with another `$` later on the same line.

## 7. Embeds (Three.js, SVG, and more)

### Three.js iframe

Drop a static widget under `static/embeds/<name>/` (an `index.html` plus any JS/CSS). Reference it:

````markdown
```embed
type: three
src: embeds/cube/index.html
height: 420
title: A colorful rotating cube
```
````

The build emits a responsive iframe pointing at `base_url + src`. The sample cube loads Three.js from `esm.sh`, so the page needs network access. The widget itself has no build step — only static files.

### Inline SVG

````markdown
```embed
type: svg
src: shapes.svg
title: Four vertical bars
```
````

The builder looks under `static/` and `content/media/` and inlines the SVG markup.

### Adding a new embed type

Edit the `EMBED_RENDERERS` dict in `ssg/markdown.py`. Unknown `type` values fail the build with a clear error instead of being dropped. New widgets that fit the iframe pattern can reuse `type: three` with a different `src`.

## 8. Local preview

```bash
python build.py
python3 -m http.server -d site 8080
```

Open http://127.0.0.1:8080/ — not a `file://` path — so relative URLs, modules, and CDN scripts work.

Include drafts:

```bash
python build.py --drafts
```

## 9. Configure design

Edit `theme/theme.yaml`, then rebuild. Tokens include:

- Typography: `font_body`, `font_mono`, `font_size_root`, `font_weight_normal`, `font_weight_bold`, `line_height`
- Colors: `color_bg`, `color_text`, `color_muted`, `color_link`, `color_nav_bg`, `color_nav_text`, `color_code_bg`, callout border/background pairs
- Layout: `content_width`, `toc_width`, `page_padding`, `max_page_width`

The build writes `site/css/tokens.css` from this file. You do not need to edit CSS for typography or color changes. Structural layout lives in `theme/css/base.css` and already reads only CSS variables.

## 10. Configure the site

Edit `config/site.yaml`:

- `title`, `description`, `author`, `language`
- `nav` — list of `{title, href}` (site paths start with `/`)
- `social` — list of `{title, href, icon}` (`github` and `rss` icons are built in)
- `base_url` — see the next section

Every internal link and asset URL goes through a small helper so `base_url` is applied consistently.

## 11. Publish on GitHub Pages

### a. User or organization site

1. Create a repository named `<user>.github.io` (or `<org>.github.io`).
2. Keep `base_url: ""` in `config/site.yaml`.
3. Push this project to the `main` branch (source files, not a hand-built `site/`).
4. In the repo: **Settings → Pages → Build and deployment → Source: GitHub Actions**.
5. The workflow in `.github/workflows/pages.yml` installs dependencies, runs `python build.py`, uploads `site/`, and deploys with `actions/deploy-pages`.
6. After the Action is green, the site is at `https://<user>.github.io/`.

### b. Project site

1. Use any repository name, for example `my-notes`.
2. Set `base_url: "/my-notes"` (leading slash, **no** trailing slash).
3. Push and enable Pages with Source: GitHub Actions, same as above.
4. The live URL is `https://<user>.github.io/my-notes/`.

If `base_url` is wrong, CSS, images, and nav links break. View page source: stylesheet `href` values and image `src` values should start with `/my-notes/` for a project site, or with `/css/` and `/media/` for a user site.

## 12. What the workflow does

On every push to `main` (and on `workflow_dispatch`):

1. Checks out the repo.
2. Sets up Python and installs `requirements.txt`.
3. Runs `python build.py`, writing into `site/`.
4. Uploads `site/` with `actions/upload-pages-artifact`.
5. Deploys with `actions/deploy-pages`.

`site/` is gitignored — CI builds it fresh. The builder also writes `site/.nojekyll` so GitHub Pages does not run Jekyll and so paths that start with underscores are not stripped.

Permissions in the workflow: `contents: read`, `pages: write`, `id-token: write`.

## 13. Custom domain (optional)

Add a `static/CNAME` file whose only line is your domain (for example `notes.example.com`). It is copied into `site/CNAME` on build. Point DNS with an apex **A** record to GitHub’s Pages IPs or a **CNAME** for a subdomain to `<user>.github.io`, then confirm the custom domain under **Settings → Pages**.

## 14. Checklist

- [ ] Front matter includes a valid `date: YYYY-MM-DD`.
- [ ] Image paths resolve under `content/media/` (or absolute URLs).
- [ ] Figure captions use a following line starting with `Figure:`.
- [ ] Mermaid fences use language tag `mermaid`.
- [ ] Math uses `$…$` / `$$…$$` (or `\(...\)` / `\[…\]`); literal dollars are `\$`.
- [ ] `python build.py` exits 0 locally.
- [ ] You commit source (`content/`, `config/`, `theme/`, `ssg/`, …), not `site/`.
- [ ] GitHub Actions run is green.
- [ ] Live URL loads CSS (view source and confirm `base_url` prefixes).

## 15. What this does not do

There are no comments, no CMS, no full-text search, and no client-side SPA. The output is plain static files. If you need those features, add them as separate services or scripts — this generator stays small on purpose.
