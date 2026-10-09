---
title: About
description: What this site is and where to configure it.
---

This is a static blog. Pages and posts are markdown files; a small Python build turns them into HTML in the `site/` folder. There is no database and no client-side router.

Edit `config/site.yaml` for the site title, author, navigation, social links, and `base_url`. Edit `theme/theme.yaml` for fonts, colors, and column widths, then run `python build.py` again. Publishing steps live in `docs/PUBLISHING.md`.
