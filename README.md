# The Reading Room

A one-page index of the blogs and Bluesky accounts I read. A GitHub Action
runs `build.py` every hour, which fetches each feed, adds new posts to
`data/items.json`, and deploys `public/index.html` to GitHub Pages.

No dependencies: Python 3 standard library only.

## Setup (about 5 minutes)

1. **Create the repo** (public is simplest; Pages on a private repo needs a paid plan).
   Push these files to its `main` branch.
2. **Turn on Pages:** repo → Settings → Pages → *Build and deployment* →
   Source: **GitHub Actions**.
3. **Let the workflow push its history file:** Settings → Actions → General →
   *Workflow permissions* → **Read and write permissions** → Save.
4. **Run it once:** Actions tab → *refresh* → **Run workflow**.
   (It also runs on every push to `main` and at :17 past every hour.)
5. Open **https://&lt;your-username&gt;.github.io/&lt;repo-name&gt;/**.

If step 4 fails at "deploy", go to Settings → Environments → `github-pages` and
make sure `main` is allowed to deploy (it is by default).

## Front pages

The grey "Front pages" column is a live snapshot of the top 15 stories on
Hacker News (via its official Algolia API) and Lobsters, refreshed each run.
It is not kept as history. Change `FRONT_N` in `build.py` to show more or fewer.

## Adding or changing people

Edit `sources.json`. Each entry takes:

| key     | meaning                                              |
|---------|------------------------------------------------------|
| `name`  | display name                                         |
| `color` | background for their square and their posts          |
| `bsky`  | Bluesky handle (optional)                            |
| `site`  | homepage link (optional)                             |
| `feed`  | RSS or Atom URL (optional)                           |

Feeds that fail are listed in a small "feeds failed" note at the bottom of the
page; the rest of the page still builds.

## Running locally

```bash
python3 build.py && open public/index.html
```

## Notes

- Bluesky posts come from the public AppView API (no login). Replies and
  reposts are left out.
- Bluesky posts are kept for 60 days; each person's 5 newest blog posts are
  always kept.
- Scheduled workflows on GitHub can run a few minutes late, and GitHub pauses
  them after 60 days without commits. The hourly history commit keeps it alive.
