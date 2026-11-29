#!/usr/bin/env python3
"""Open the morning watchlist issue: new votes that match a topic in topics.yml (Congress)
or in states/<state>/topics.yml (state legislatures, each in its own section).

GitHub emails the repository owner about each new issue. Ticking a box in the issue
adds that measure to highlights.yml or states/<state>/highlights.yml (see promote.py and
.github/workflows/promote.yml).

    python pipeline/watchlist.py watch.json [watch-states.json]   (needs GH_TOKEN and GITHUB_REPOSITORY)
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
STATE_PER_TOPIC = 3   # state legislature votes listed per topic in the email (the rest are on the state's page)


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


def state_lines(smatches: list) -> list[str]:
    """One section per state legislature: votes on bills already highlighted, then new matches by topic."""
    lines = []
    by_state: dict[str, list] = {}
    for m in smatches:
        by_state.setdefault(m["state"], []).append(m)
    for st, items in by_state.items():
        name = items[0].get("stateName", st)
        page = f"{SITE}/states/{items[0].get('slug', st.lower())}/"
        lines += [f"## {clean(items[0].get('bodyName') or name + ' legislature')}", "",
                  f"_Divided votes only (at least 10% voted the other way), up to {STATE_PER_TOPIC} per topic, closest first. "
                  f"Every vote is on the [{clean(name)} page]({page})._", ""]

        def line(m: dict) -> str:
            step = re.sub(rf"\s*{re.escape(m.get('res') or '@@')}\s*$", "", m.get("act") or m.get("q", ""))
            return (f"**{clean(m.get('chamberName', ''))}** · {ap_date(m['date'], False)} · {clean(m.get('bill', ''))}: "
                    f"{clean(m.get('title', ''))[:180]} · {clean(step)} · **{clean(m.get('res', ''))} {m['tot'][0]}–{m['tot'][1]}** · "
                    f"[official tally]({m.get('src', page)}) · [on the map]({page}#/{m['id']})")
        followed = [m for m in items if m.get("hl")]
        if followed:
            lines += [f"### New votes on {clean(name)} bills already in Highlights", "",
                      "_These were added to the site automatically. Nothing to do unless you want to update the summary._", ""]
            lines += [f"- **{clean(m.get('hlName', ''))}** · " + line(m) for m in followed]
            lines.append("")
        by_topic: dict[str, list] = {}
        for m in items:
            if not m.get("hl") and m.get("topicNames"):
                by_topic.setdefault(m["topicNames"][0], []).append(m)
        for topic, ms in by_topic.items():
            lines += [f"### {clean(name)}: {topic}", ""]
            # Closest votes first (smallest gap between Yea and Nay), then the newest.
            ms = sorted(ms, key=lambda m: (abs(m["tot"][0] - m["tot"][1]) / max(1, m["tot"][0] + m["tot"][1]), m["date"]))
            rest = len(ms) - STATE_PER_TOPIC
            for m in ms[:STATE_PER_TOPIC]:
                marker = json.dumps({"state": st, "id": m["id"], "session": m["s"], "bill": m.get("bill", ""),
                                     "topic": m["topics"][0], "title": clean(m.get("title", ""))[:140]},
                                    ensure_ascii=True).replace("--", "—")
                also = m["topicNames"][1:]
                lines.append(f"- [ ] " + line(m) + (f" · also: {', '.join(also)}" if also else "") + f" <!-- hl:{marker} -->")
            if rest > 0:
                lines.append(f"- _…and {rest} more divided {'vote' if rest == 1 else 'votes'} on this topic: "
                             f"see the [{clean(name)} page]({page}) (pick “{topic}” under All votes)._")
            lines.append("")
    return lines


def main() -> int:
    data = json.load(open(sys.argv[1], encoding="utf-8"))
    matches = data.get("matches") or []
    smatches = []
    if len(sys.argv) > 2 and os.path.exists(sys.argv[2]):
        smatches = json.load(open(sys.argv[2], encoding="utf-8")).get("matches") or []
    total = len(matches) + len(smatches)
    if not total:
        print("No new votes on watched topics today.")
        return 0
    followed = [m for m in matches if m.get("hl")]
    by_topic: dict[str, list] = {}
    for m in matches:
        if not m.get("hl"):
            by_topic.setdefault(m["topicNames"][0], []).append(m)
    lines = [
        f"**{total} new vote{'s' if total != 1 else ''} on your watched topics** "
        f"(checked {ap_date(data['date'])}).",
        "",
        "Tick a box to add that measure to the **Highlights** at the top of its page. It goes live "
        "within a few minutes, and every later vote on the same bill is added automatically. To add a "
        "Res Plebis summary or change the headline afterward, edit `highlights.yml` (Congress) or "
        "`states/<state>/highlights.yml` (for example `states/md/highlights.yml` for Maryland).",
        "",
    ]
    if matches and smatches:
        lines += ["## Congress", ""]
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
    lines += state_lines(smatches)
    lines.append("_Sent automatically by the daily update. Topics are listed in `topics.yml` and `states/<state>/topics.yml`._")
    try:
        api("GET", "/labels/watchlist")
    except urllib.error.HTTPError as e:
        if e.code != 404:
            raise
        api("POST", "/labels", {"name": "watchlist", "color": "7A1F2B",
                                "description": "Morning list of new votes on watched topics"})
    issue = api("POST", "/issues", {
        "title": f"Watchlist: {total} new vote{'s' if total != 1 else ''} on your topics · {ap_date(data['date'])}",
        "body": "\n".join(lines), "labels": ["watchlist"]})
    print(f"Opened watchlist issue #{issue['number']}: {issue['html_url']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
