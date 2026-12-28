# reading-room

A static page that collects recent blog, Bluesky and Mastodon posts from the people listed in `sources.json`, with the Hacker News, Lobsters and NPR front pages alongside. A GitHub Action runs `build.py` once a day in the evening, saves new posts to `data/items.json`, and deploys the page to GitHub Pages at https://kingishb.github.io/reading-room/. Written by Claude; it uses only the Python standard library.

## Build

```bash
python3 build.py
```

This writes `public/index.html`. To add or change a person, edit `sources.json`. The 7-day list shows each person's 5 most-liked social posts per day (reposts count half); set `"per_day"` on a person to change that. A person's replies to their own posts are grouped into one box per thread.
