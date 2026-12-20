#!/usr/bin/env python3
"""Fetch blogs + Bluesky posts for the people in sources.json, merge them into
data/items.json (so the page accumulates history between runs), and write
public/index.html. Standard library only."""

import html
import json
import re
import sys
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

ROOT = Path(__file__).parent
STATE = ROOT / "data" / "items.json"
OUT = ROOT / "public" / "index.html"
KEEP_DAYS = 60
RIVER_DAYS = 7
UA = "reading-room/0.1 (personal feed reader)"
BSKY = "https://public.api.bsky.app/xrpc/app.bsky.feed.getAuthorFeed"
ATOM = "{http://www.w3.org/2005/Atom}"


def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=20) as r:
        return r.read()


def parse_date(s):
    if not s:
        return None
    s = s.strip()
    try:
        d = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        try:
            d = parsedate_to_datetime(s)
        except (TypeError, ValueError):
            return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d.astimezone(timezone.utc)


def fetch_blog(person):
    root = ET.fromstring(get(person["feed"]))
    items = []
    if root.tag == ATOM + "feed":
        for e in root.findall(ATOM + "entry"):
            link = next((l.get("href") for l in e.findall(ATOM + "link")
                         if l.get("rel", "alternate") == "alternate"), None)
            when = e.findtext(ATOM + "published") or e.findtext(ATOM + "updated")
            items.append((e.findtext(ATOM + "title"), link, when))
    else:
        for e in root.iter("item"):
            when = e.findtext("pubDate") or e.findtext("{http://purl.org/dc/elements/1.1/}date")
            items.append((e.findtext("title"), e.findtext("link"), when))
    out = []
    for title, link, when in items:
        d = parse_date(when)
        if link and d:
            out.append({"id": link.strip(), "kind": "blog", "url": link.strip(),
                        "text": (title or "(untitled)").strip(), "when": d.isoformat()})
    return out


def strip_html(s):
    s = re.sub(r"</p>\s*<p>", "\n\n", s or "")
    s = re.sub(r"<br\s*/?>", "\n", s)
    return html.unescape(re.sub(r"<[^>]+>", "", s)).strip()


def fetch_mastodon(person):
    user, host = person["mastodon"].lstrip("@").split("@")
    acct = json.loads(get(f"https://{host}/api/v1/accounts/lookup?acct={urllib.parse.quote(user)}"))
    q = urllib.parse.urlencode({"exclude_replies": "true", "exclude_reblogs": "true", "limit": 40})
    out = []
    for st in json.loads(get(f"https://{host}/api/v1/accounts/{acct['id']}/statuses?{q}")):
        d = parse_date(st.get("created_at"))
        if not d:
            continue
        card = st.get("card") or {}
        out.append({"id": st["uri"], "kind": "mastodon", "url": st.get("url") or st["uri"],
                    "text": strip_html(st.get("content")),
                    "link": card.get("url"), "link_title": card.get("title"),
                    "when": d.isoformat()})
    return out


def fetch_bsky(person):
    q = urllib.parse.urlencode({"actor": person["bsky"], "filter": "posts_no_replies", "limit": 40})
    data = json.loads(get(f"{BSKY}?{q}"))
    out = []
    for item in data.get("feed", []):
        if item.get("reason"):  # skip reposts
            continue
        post = item["post"]
        rec = post.get("record", {})
        rkey = post["uri"].rsplit("/", 1)[-1]
        url = f"https://bsky.app/profile/{post['author']['handle']}/post/{rkey}"
        ext = (post.get("embed") or {}).get("external") or {}
        d = parse_date(rec.get("createdAt"))
        if not d:
            continue
        out.append({"id": post["uri"], "kind": "bsky", "url": url,
                    "text": rec.get("text", "").strip(),
                    "link": ext.get("uri"), "link_title": ext.get("title"),
                    "when": d.isoformat()})
    return out


FRONT_N = 15


def fetch_hn():
    data = json.loads(get("https://hn.algolia.com/api/v1/search?tags=front_page&hitsPerPage=50"))
    hits = sorted(data["hits"], key=lambda h: h.get("points") or 0, reverse=True)[:FRONT_N]
    return [{"title": h["title"],
             "url": h.get("url") or f"https://news.ycombinator.com/item?id={h['objectID']}",
             "comments": f"https://news.ycombinator.com/item?id={h['objectID']}",
             "points": h.get("points") or 0, "n": h.get("num_comments") or 0} for h in hits]


def fetch_lobsters():
    data = json.loads(get("https://lobste.rs/hottest.json"))[:FRONT_N]
    return [{"title": h["title"], "url": h.get("url") or h["comments_url"],
             "comments": h["comments_url"], "points": h.get("score", 0),
             "n": h.get("comment_count", 0), "tags": h.get("tags", [])} for h in data]


def refresh():
    people = json.loads((ROOT / "sources.json").read_text())
    state = json.loads(STATE.read_text()) if STATE.exists() else {"items": {}, "errors": {}}
    state["errors"] = {}
    for p in people:
        for kind, fn, key in (("blog", fetch_blog, "feed"), ("bsky", fetch_bsky, "bsky"),
                               ("mastodon", fetch_mastodon, "mastodon")):
            if not p.get(key):
                continue
            try:
                for it in fn(p):
                    it["who"] = p["name"]
                    state["items"].setdefault(it["id"], it).update(it)
            except Exception as e:  # one bad feed shouldn't sink the page
                state["errors"][f"{p['name']} ({kind})"] = str(e)[:200]
                print(f"warn: {p['name']} {kind}: {e}", file=sys.stderr)
    cutoff = datetime.now(timezone.utc) - timedelta(days=KEEP_DAYS)
    # bsky posts age out; always keep each person's 5 newest blog posts, however old
    newest = sorted(state["items"].values(), key=lambda i: i["when"], reverse=True)
    keep, blogs = {}, {}
    for it in newest:
        if it["kind"] == "blog":
            blogs[it["who"]] = blogs.get(it["who"], 0) + 1
            if blogs[it["who"]] <= 5:
                keep[it["id"]] = it
        elif parse_date(it["when"]) >= cutoff:
            keep[it["id"]] = it
    state["items"] = keep
    # front pages are a snapshot, not history
    state.setdefault("front", {})
    for name, fn in (("Hacker News", fetch_hn), ("Lobsters", fetch_lobsters)):
        try:
            state["front"][name] = fn()
        except Exception as e:
            state["errors"][name] = str(e)[:200]
            print(f"warn: {name}: {e}", file=sys.stderr)
    state["updated"] = datetime.now(timezone.utc).isoformat()
    STATE.parent.mkdir(exist_ok=True)
    STATE.write_text(json.dumps(state, indent=1, sort_keys=True))
    return people, state


# ---------------------------------------------------------------- rendering

def esc(s):
    return html.escape(s or "", quote=True)


def slug(s):
    return "".join(c if c.isalnum() else "-" for c in s.lower()).strip("-")


def clip(s, n):
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


def stamp(iso, fmt):
    d = parse_date(iso)
    return f'<time datetime="{esc(iso)}" data-fmt="{fmt}">{d.strftime("%b %-d, %H:%M")} UTC</time>'


def entry(it, color=None, short=False):
    tag = it["kind"]
    style = f' style="--c:{color}"' if color else ""
    body = esc(clip(it["text"], 240 if short else 600)) or "<i>(no text)</i>"
    if it["kind"] == "blog":
        body = f'<a class="title" href="{esc(it["url"])}">{body}</a>'
    else:
        body = f'<p>{body}</p>'
        if it.get("link"):
            body += f'<p class="ext">↳ <a href="{esc(it["link"])}">{esc(clip(it.get("link_title") or it["link"], 90))}</a></p>'
    name, _, aka = it["who"].partition(" (")
    aka = f' <span class="aka">({esc(aka)}</span>' if aka else ""
    who = "" if short else f'<b>{esc(name)}{aka}</b> · '
    return (f'<div class="item {tag}{" tint" if color else ""}"{style}><div class="meta">{who}<span class="kind">{tag} · </span>'
            f'<a href="{esc(it["url"])}">{stamp(it["when"], "time")}</a></div>{body}</div>')


def render(people, state):
    items = sorted(state["items"].values(), key=lambda i: i["when"], reverse=True)
    color = {p["name"]: p["color"] for p in people}

    cards = []
    for p in people:
        mine = [i for i in items if i["who"] == p["name"]]
        blog = [i for i in mine if i["kind"] == "blog"][:2]
        sky = [i for i in mine if i["kind"] != "blog"][:3]
        links = [f'<a href="{esc(p["site"])}">site</a>'] if p.get("site") else []
        if p.get("bsky"):
            links.append(f'<a href="https://bsky.app/profile/{esc(p["bsky"])}">bsky</a>')
        if p.get("mastodon"):
            user, host = p["mastodon"].lstrip("@").split("@")
            links.append(f'<a href="https://{esc(host)}/@{esc(user)}">mastodon</a>')
        last = f'last seen {stamp(mine[0]["when"], "ago")}' if mine else "nothing yet"
        inner = "".join(entry(i, short=True) for i in blog + sky) or '<p class="quiet">—</p>'
        cards.append(
            f'<section class="card tint" id="{slug(p["name"])}" style="--c:{p["color"]}">'
            f'<h2>{esc(p["name"])}</h2><div class="links">{" · ".join(links)} · <span>{last}</span></div>'
            f'{inner}</section>')

    since = datetime.now(timezone.utc) - timedelta(days=RIVER_DAYS)
    river, day = [], None
    for it in items:
        d = parse_date(it["when"])
        if d < since:
            break
        if d.date() != day:
            day = d.date()
            river.append(f'<h3>{d.strftime("%A, %B %-d")}</h3>')
        river.append(entry(it, color[it["who"]]))

    errs = "".join(f"<li>{esc(k)}: {esc(v)}</li>" for k, v in sorted(state["errors"].items()))
    errs = f'<details class="errs"><summary>{len(state["errors"])} feeds failed last run</summary><ul>{errs}</ul></details>' if errs else ""

    strip = "".join(f'<a class="tint" href="#{slug(p["name"])}" style="--c:{p["color"]}">{esc(p["name"].split(" (")[0])}</a>'
                    for p in people)
    front = []
    for name, home in (("Hacker News", "https://news.ycombinator.com"), ("Lobsters", "https://lobste.rs")):
        rows = state.get("front", {}).get(name, [])
        lis = "".join(
            f'<li><a href="{esc(r["url"])}">{esc(r["title"])}</a> '
            f'<span><a href="{esc(r["comments"])}">{r["points"]} pts · {r["n"]} comments</a>'
            f'{" · " + esc(", ".join(r.get("tags", []))) if r.get("tags") else ""}</span></li>' for r in rows)
        front.append(f'<h3><a href="{home}">{name}</a></h3><ol>{lis or "<li>unavailable</li>"}</ol>')
    return TEMPLATE.format(front="".join(front), strip=strip, updated=stamp(state["updated"], "time"), cards="\n".join(cards),
                           river="\n".join(river) or "<p>Quiet week.</p>", errs=errs, front_n=FRONT_N,
                           days=RIVER_DAYS)


TEMPLATE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>The Reading Room</title>
<meta name="claude:search" content="A personal reading index that gathers recent blog posts and Bluesky posts from a handful of writers. Each person gets a pastel square with their latest posts, followed by a day-by-day river of the last week. Plain Times New Roman, black borders, like a hand-made feed reader or planet page.">
<style>
  :root {{ color-scheme: light dark; --bg: #fbfaf6; --ink: #1a1a1a; --line: #1a1a1a; --paper: #fffdf8;
           --panel: #f4f3ef; --rule: #999; --front: #333; --mute: #444; --soft: #777; }}
  @media (prefers-color-scheme: dark) {{
    :root {{ --bg: #1b1a18; --ink: #e8e3d8; --line: #8a8478; --paper: #24221f;
             --panel: #222120; --rule: #5c5850; --front: #d2ccbf; --mute: #b5afa2; --soft: #8f897d; }}
  }}
  .tint, .item.tint {{ background: var(--c); }}
  @media (prefers-color-scheme: dark) {{ .tint, .item.tint {{ background: color-mix(in srgb, var(--c) 34%, var(--bg)); }} }}
  body {{ font-family: "Times New Roman", Times, serif; font-size: 21px; line-height: 1.35;
         background: var(--bg); color: var(--ink); margin: 0 auto; padding: 1.5em 1em 4em; max-width: 1200px; }}
  a {{ color: var(--ink); }}
  h1 {{ font-size: 2.6em; font-weight: normal; margin: 0; }}
  h1 + p {{ margin: .2em 0 1.5em; color: var(--mute); }}
  h2 {{ font-size: 1.35em; font-weight: normal; margin: 0 0 .1em; }}
  h3 {{ font-weight: normal; font-style: italic; font-size: 1.2em; margin: 1.2em 0 .4em; border-bottom: 1px solid var(--line); }}
  .grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(340px, 1fr)); gap: 14px; }}
  .card {{ border: 1px solid var(--line); padding: .8em 1em; min-height: 340px; }}
  .links {{ font-size: .8em; margin-bottom: .6em; color: var(--mute); }}
  .item {{ border: 1px solid var(--line); background: var(--paper); padding: .45em .7em; margin: 0 0 8px; }}
  .card .item {{ font-size: .85em; }}
  .item p {{ margin: .15em 0; white-space: pre-wrap; overflow-wrap: anywhere; }}
  .item .title {{ font-size: 1.1em; }}
  .item.blog {{ border-width: 2px; }}
  .meta {{ font-size: .75em; color: var(--mute); font-variant: small-caps; letter-spacing: .03em; }}
  .meta a {{ color: var(--mute); }}
  .ext {{ font-size: .85em; }}
  .cols {{ display: grid; grid-template-columns: minmax(0, 820px) minmax(0, 1fr); gap: 36px; align-items: start; }}
  .strip a.jump {{ display: none; background: var(--panel); border-color: var(--rule); }}
  @media (max-width: 1000px) {{
    .cols {{ grid-template-columns: minmax(0, 1fr); }}
    .strip a.jump {{ display: inline-block; }}
  }}
  .front {{ font-size: .8em; color: var(--front); border: 1px solid var(--rule); padding: .4em 1em 1em; margin-top: 1.2em; background: var(--panel); }}
  .front h2 {{ font-size: 1.3em; margin: .3em 0 0; }}
  .front h3 {{ font-style: normal; font-size: 1.15em; border-bottom: 1px solid var(--rule); margin-top: 1em; }}
  .front ol {{ padding-left: 1.6em; margin: .3em 0; }}
  .front li {{ margin-bottom: .45em; }}
  .front li span, .front li span a {{ display: block; font-size: .8em; color: var(--soft); }}
  .quiet {{ color: var(--soft); }}
  .errs {{ font-size: .75em; color: var(--soft); margin-top: 2em; }}
  .strip {{ display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 1em; }}
  .strip a {{ border: 1px solid var(--line); padding: .15em .55em; font-size: .85em; text-decoration: none; }}
  .strip a:hover {{ text-decoration: underline; }}
  .by {{ margin: 2.5em 0 .6em; border-bottom: 1px solid var(--line); }}
  @media (max-width: 600px) {{
    body {{ font-size: 19px; padding: 1em .8em 3em; }}
    h1 {{ font-size: 2em; }}
    h1 + p {{ margin-bottom: .8em; font-size: .9em; }}
    .strip {{ flex-wrap: nowrap; overflow-x: auto; margin: 0 -.8em .5em; padding: 0 .8em 6px; }}
    .strip a {{ flex: none; }}
    .meta .aka, .item:not(.card .item) .kind {{ display: none; }}
    .card {{ min-height: 0; }}
    h3 {{ margin-top: .9em; }}
  }}
</style></head>
<body>
<h1>The Reading Room</h1>
<p>The last {days} days of everyone, newest first. Updated {updated}.</p>
<nav class="strip"><a class="jump" href="#front">Front pages ↓</a>{strip}</nav>

<div class="cols">
<div class="river" id="river">
{river}
</div>
<aside class="front" id="front">
<h2>Front pages</h2>
<p class="quiet">Right now, top {front_n} each.</p>
{front}
</aside>
</div>

<h2 class="by">By person</h2>
<div class="grid" id="people">
{cards}
</div>
{errs}
<script>
  // show times in the reader's own timezone
  const now = Date.now();
  for (const t of document.querySelectorAll("time")) {{
    const d = new Date(t.dateTime);
    if (t.dataset.fmt === "ago") {{
      const h = (now - d) / 36e5;
      t.textContent = h < 1 ? "just now" : h < 24 ? Math.round(h) + "h ago" : Math.round(h / 24) + "d ago";
    }} else {{
      t.textContent = d.toLocaleString(undefined, {{ month: "short", day: "numeric", hour: "numeric", minute: "2-digit" }});
    }}
  }}
</script>
</body></html>
"""


if __name__ == "__main__":
    people, state = refresh()
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(render(people, state))
    print(f"wrote {OUT} with {len(state['items'])} items, {len(state['errors'])} errors")
