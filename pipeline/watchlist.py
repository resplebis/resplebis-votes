#!/usr/bin/env python3
"""Open the morning watchlist issue: new votes that match a topic in topics.yml.

GitHub emails the repository owner about each new issue. Ticking a box in the issue
adds that measure to highlights.yml (see promote.py and .github/workflows/promote.yml).

    python pipeline/watchlist.py watch.json      (needs GH_TOKEN and GITHUB_REPOSITORY)
"""
from __future__ import annotations

import json
import os
import re
import sys
import urllib.error
import urllib.request

MON = ["Jan.", "Feb.", "March", "April", "May", "June", "July", "Aug.", "Sept.", "Oct.", "Nov.", "Dec."]
SITE = "https://votes.resplebis.com"


def ap_date(iso: str, year: bool = True) -> str:
    y, m, d = (int(x) for x in iso[:10].split("-"))
    return f"{MON[m - 1]} {d}" + (f", {y}" if year else "")


def clean(text: str) -> str:
    """Plain text safe for a Markdown list item."""
    text = re.sub(r"\s+", " ", text or "").strip()
    return text.replace("<", "‹").replace(">", "›").replace("@", "@​").replace("[", "(").replace("]", ")")


def label(m: dict) -> str:
    vt = m.get("vt") or ""
    squash = lambda s: re.sub(r"[\s.]", "", re.sub(r",?\s*as amended\.?$", "", s or "", flags=re.I)).lower()  # noqa: E731
    if m["ch"] == "s" and vt and squash(vt.split(";")[0]) != squash(m.get("legis")):
        return vt
    if m.get("amdt") and m["ch"] == "h":
        return f"{m['amdt']} to {m['legis']}" + (f": {m['amdtText']}" if m.get("amdtText") else f" ({m.get('title', '')})")
    return f"{m['legis']}: {m.get('title', '')}" if m.get("legis") else (m.get("title") or m.get("q", ""))


def api(method: str, path: str, body: dict | None = None):
    req = urllib.request.Request(
        f"https://api.github.com/repos/{os.environ['GITHUB_REPOSITORY']}{path}",
        data=json.dumps(body).encode() if body is not None else None, method=method,
        headers={"Authorization": f"Bearer {os.environ['GH_TOKEN']}", "Accept": "application/vnd.github+json",
                 "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "votes-map-watchlist"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read() or b"null")


def main() -> int:
    data = json.load(open(sys.argv[1], encoding="utf-8"))
    matches = data.get("matches") or []
    if not matches:
        print("No new votes on watched topics today.")
        return 0
    followed = [m for m in matches if m.get("hl")]
    by_topic: dict[str, list] = {}
    for m in matches:
        if not m.get("hl"):
            by_topic.setdefault(m["topicNames"][0], []).append(m)
    lines = [
        f"**{len(matches)} new vote{'s' if len(matches) != 1 else ''} on your watched topics** "
        f"(checked {ap_date(data['date'])}).",
        "",
        "Tick a box to add that measure to the **Highlights** at the top of the site. It goes live "
        "within a few minutes, and every later vote on the same bill is added automatically. To add a "
        "Res Plebis summary or change the headline afterward, edit `highlights.yml`.",
        "",
    ]
    if followed:
        lines += ["### New votes on measures already in Highlights", "",
                  "_These were added to the site automatically. Nothing to do unless you want to update the summary._", ""]
        for m in followed:
            chamber = "House" if m["ch"] == "h" else "Senate"
            lines.append(f"- **{clean(m.get('hlName', ''))}** · {chamber} roll call {m['roll']} · {ap_date(m['date'], False)} · "
                         f"{clean(m.get('q', ''))} · **{clean(m.get('result', ''))} {m['tot'][0]}–{m['tot'][1]}** · "
                         f"[official record]({m.get('src', SITE)}) · [on the map]({SITE}/#/{m['id']})")
        lines.append("")
    for topic, items in by_topic.items():
        lines += [f"### {topic}", ""]
        for m in items:
            chamber = "House" if m["ch"] == "h" else "Senate"
            also = [t for t in m["topicNames"][1:]]
            headline = clean(m.get("title") or label(m))
            if len(headline) > 140:
                headline = headline[:140].rsplit(" ", 1)[0] + "…"
            marker = json.dumps({
                "id": m["id"], "ch": m["ch"], "roll": m["roll"], "year": int(m["date"][:4]), "c": m["c"],
                "legis": m.get("legis", ""), "topic": m["topics"][0], "title": headline},
                ensure_ascii=True).replace("--", "—")
            lines.append(
                f"- [ ] **{chamber} roll call {m['roll']}** · {ap_date(m['date'], False)} · {clean(label(m))[:220]} · "
                f"{clean(m.get('q', ''))} · **{clean(m.get('result', ''))} {m['tot'][0]}–{m['tot'][1]}** · "
                f"[official record]({m.get('src', SITE)}) · [on the map]({SITE}/#/{m['id']})"
                + (f" · also: {', '.join(also)}" if also else "") + f" <!-- hl:{marker} -->")
        lines.append("")
    lines.append(f"_Sent automatically by the daily update. Topics are listed in `topics.yml`._")
    try:
        api("GET", "/labels/watchlist")
    except urllib.error.HTTPError as e:
        if e.code != 404:
            raise
        api("POST", "/labels", {"name": "watchlist", "color": "7A1F2B",
                                "description": "Morning list of new votes on watched topics"})
    issue = api("POST", "/issues", {
        "title": f"Watchlist: {len(matches)} new vote{'s' if len(matches) != 1 else ''} on your topics · {ap_date(data['date'])}",
        "body": "\n".join(lines), "labels": ["watchlist"]})
    print(f"Opened watchlist issue #{issue['number']}: {issue['html_url']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
