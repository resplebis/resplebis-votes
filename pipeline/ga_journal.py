"""Reads the Georgia House and Senate Journals: one PDF per chamber and session, thousands of pages long.

    pages (text) -> lines, each with its page and legislative day -> roll calls -> the bill, the question and the outcome

Both chambers print every member on every roll call: Y, N, E (excused) or nothing (not voting), and vacant seats. So a
roll call is only used if each member serving that day is on it exactly once and the Yea and Nay votes add up to the
totals printed after it (state_ga.check). This file only reads; it fetches and saves nothing.
"""
from __future__ import annotations

import bisect
import datetime as dt
import io
import logging
import re

MONTHS = {m: i for i, m in enumerate("january february march april may june july august september october november december".split(), 1)}
WEEKDAY = r"(?:Mon|Tues|Wednes|Thurs|Fri|Satur|Sun)day"
DATE = re.compile(rf"\s*({WEEKDAY}),? ([A-Za-z]+) (\d{{1,2}}),? (\d{{4}})\s*(\d{{1,5}})?\s*", re.I)
EVEN = re.compile(r"\s*\d{1,5}\s+JOURNAL OF THE (?:HOUSE|SENATE)\s*")
BILL = r"(HB|SB|HR|SR)\s*(\d{1,4})\s*(EX)?"
ANY = re.compile(rf"\b{BILL}\b")
HEAD = re.compile(rf"\s*{BILL}\s*\.?\s+By\b")                      # "HB 144. By Representatives Newton of the 127th, …"
ENTRY = re.compile(rf"\s*{BILL}\s+(?!By\b)(\S.*)")                 # a line of a calendar: "SB 171 Quality Basic Education Act; …"
TOTALS = re.compile(r"\b(?:ayes|yeas) were:? (\d+),? (?:and )?(?:the )?nays:?(?: were)? (\d+)", re.I)
VACANT = re.compile(r"VACANT\s*\(?\s*(\d+)\s*(?:ST|ND|RD|TH)?\s*\)?", re.I)
SUFFIX = re.compile(r",?\s+(Jr\.?|Sr\.?|II|III|IV)$", re.I)


def pdf_pages(raw: bytes) -> list[str]:
    """The text of each page. (pypdf is only needed when a Journal is read.)"""
    from pypdf import PdfReader
    logging.getLogger("pypdf").setLevel(logging.ERROR)          # it notes every unusual font
    return [p.extract_text() or "" for p in PdfReader(io.BytesIO(raw)).pages]


def squeeze(s: str) -> str:
    return re.sub(r"\s+", " ", s.replace("’", "'").replace("‘", "'")).strip()


def key_of(m) -> str:
    """A match of BILL -> 'HB144', or 'HB1EX' for a special session's."""
    return f"{m.group(1).upper()}{int(m.group(2))}{m.group(3) or ''}"


def keys_in(text: str) -> list[str]:
    return list(dict.fromkeys(key_of(m) for m in ANY.finditer(text)))


def a_date(m) -> str:
    """ISO date if the weekday printed fits it, else '' (the Journals have a few misprints, such as 2925)."""
    month = MONTHS.get(m.group(2).lower())
    try:
        d = dt.date(int(m.group(4)), month or 0, int(m.group(3)))
    except ValueError:
        return ""
    return d.isoformat() if f"{d:%A}".lower() == m.group(1).lower() else ""


def lines_of(pages: list[str]) -> list[tuple[str, int, str]]:
    """(text, page in the PDF counted from 1, legislative day) for every line, without the running heads.

    A legislative day starts on a new page, with the place ('Atlanta, Georgia') and the date. If that date is misprinted,
    the day's running heads are used."""
    raw, days = [], []                      # days: [first line, date where it starts, {date in running heads: times}]
    for i, text in enumerate(pages, 1):
        rows = text.split("\n")
        for k, x in enumerate(rows):
            if k < 3 and EVEN.fullmatch(x):
                continue
            m = DATE.fullmatch(x) if len(x) < 60 else None
            if m and k < 3 and m.group(5) and x.upper() == x:          # 'MONDAY, JANUARY 13, 2025 5'
                if days and a_date(m):
                    days[-1][2][a_date(m)] = days[-1][2].get(a_date(m), 0) + 1
                continue
            if m and not m.group(5) and any(re.search(r"Atlanta, Georgia\s*$", r[0]) for r in raw[-4:]):
                days.append([len(raw), a_date(m), {}])
            raw.append((x.rstrip(), i))
    out, n, now = [], 0, ""
    for k, (x, i) in enumerate(raw):
        while n < len(days) and days[n][0] <= k:
            heads = days[n][2]
            now = days[n][1] or (max(heads, key=heads.get) if heads else "")
            n += 1
        out.append((x, i, now))
    return out


# ---------------------------------------------------------------- roll calls

def tokens(names: set[str]):
    """Reads 'Y Albers', '    Buckner', 'Y Harbin N Merritt' (two columns run together), 'VACANT  94', 'Walker (PRS)'."""
    alt = "|".join(sorted((re.escape(n).replace(r"\ ", r"\s+") for n in names), key=len, reverse=True))
    one = rf"(?:([YNEPC])\s+|\s*)(VACANT\s*\(?\s*\d+\s*(?:ST|ND|RD|TH)?\s*\)?|(?:{alt})(?:,\s?(?:Speaker|[A-Z][A-Za-z]{{0,3}}\.?))?(?:\s*\(PRS\))?)(?=\s|$)"
    each, whole = re.compile(one), re.compile(rf"(?:{one}\s*)+")

    def read(line: str):
        s = line.replace("’", "'").rstrip()
        return [(m.group(1) or "", squeeze(m.group(2))) for m in each.finditer(s)] if s.strip() and whole.fullmatch(s) else None
    return read


def roll_calls(L: list, read) -> list[dict]:
    """Every list of names printed after 'the vote was as follows:', up to the sentence that gives its totals."""
    out, i, last = [], 0, 0
    while i < len(L):
        if not re.search(r"\bfollows:\s*\d{0,3}\s*$", L[i][0]) or not re.search(r"\bvote was\b|\bwas as\b", " ".join([x[0] for x in L[max(0, i - 12):i + 1] if x[0].strip()][-3:])):
            i += 1
            continue
        names, odd, j, end = [], [], i + 1, 0
        while j < len(L) and j < i + 420:
            x = L[j][0]
            got = read(x)
            if got:
                names += got
            elif TOTALS.search(" ".join(y[0] for y in L[j:j + 4])) and re.match(r"\s*(?:On|The|Upon)\b", x):
                end = j
                break
            elif re.search(r"\bfollows:\s*$", x) or len(names) > 20 and re.search(r"\breceived \d+\b", x):
                break
            elif x.strip() and not re.fullmatch(r"\s*\d{1,3}\s*", x):          # not a blank line or the number of a vacant seat
                odd.append(squeeze(x))
            j += 1
        if len(names) >= 20 and end:
            t = TOTALS.search(squeeze(" ".join(y[0] for y in L[end:end + 5])))
            out.append({"at": i, "end": end, "page": L[i][1], "day": L[i][2], "names": names, "odd": odd, "Y": int(t.group(1)), "N": int(t.group(2)), "since": last})
            i = last = end
        else:
            if len(names) >= 20:
                out.append({"at": i, "end": j, "page": L[i][1], "day": L[i][2], "names": names, "odd": odd, "Y": None, "N": None, "since": last})
                last = j
            i = max(j, i + 1) if len(names) >= 20 else i + 1
    return out


# ---------------------------------------------------------------- what a roll call was about

def paragraphs(L: list, a: int, b: int) -> list[tuple[int, str]]:
    """[(line number, text)] between two lines; a paragraph ends at a blank line or where a bill's heading starts."""
    out, cur, at = [], [], a
    for k in range(max(a, 0), min(b, len(L))):
        x = L[k][0].strip()
        if cur and (not x or HEAD.match(x) or HEAD.match(cur[0]) and re.match(r"A (?:BILL|RESOLUTION)\b", x)):          # a heading, and the caption under it
            out.append((at, squeeze(" ".join(cur))))
            cur = []
        if x:
            if not cur:
                at = k
            cur.append(x)
    if cur:
        out.append((at, squeeze(" ".join(cur))))
    return out


# What introduces a list of bills says whether the chamber took them up for a vote or was only told about them
# (messages from the other chamber, first readings, bills put off to another day).
TAKEN = re.compile(r"\b(?:taken up|(?:be|was) taken from the table|put upon (?:its|their) (?:passage|adoption)|be engrossed|reconsider its action in \w+ the following|calendar was resumed)\b"
                   r"|\bfollowing resolution(?: of the (?:house|senate))? was read:$", re.I)
TOLD = re.compile(r"\bfollowing (?:\w+ ){0,3}(?:bills?|resolutions?|legislation)\b.{0,400}[:.]$|\bmessages? (?:was|were) received\b", re.I)
OWN = re.compile(r"^(?:The (?:Bills?|Resolutions?)|(?:HB|SB|HR|SR) ?\d+(?:EX)?), having (?:received|failed to receive)\b|^On the (?:passage|adoption|motion)\b.{0,60}\b(?:ayes|yeas) were\b|\bwas placed on the Table\.$")
ACT = re.compile(r"\bA(?:N)? (?:ACT|BILL|RESOLUTION)\b")


def taken_up(P: list) -> list[tuple[int, str]]:
    """[(index in P, bill)] for the headings of the bills a chamber itself took up, in order."""
    out, live = [], True
    for n, (_, t) in enumerate(P):
        m = HEAD.match(t)
        if m:
            if live:
                out.append((n, key_of(m)))
        elif TAKEN.search(t):
            live = True
            named = keys_in(t)
            if len(named) == 1 and (not out or out[-1][1] != named[0]) and re.search(r"\btaken from the table\b", t, re.I):          # no heading: "HB 466 … was taken from the Table"
                out.append((n, named[0]))
        elif TOLD.search(t):
            live = False
        elif OWN.search(t):          # the chamber's own vote: what follows without an introduction is the next bill on its calendar
            live = True
    return out


OPENING = re.compile(r"(?:A BILL\b|A RESOLUTION\b|AN ACT\b|(?:Proposing|Creating|Urging|Encouraging|Commending|Recognizing|Authorizing|Honoring|Designating|Ratifying) \w)")
# An amendment that puts a new caption on the bill: "Amend the substitute to SB 33 (LC 44 3560S) by deleting lines 1 through the end and inserting … : To amend …"
WHOLE = re.compile(r"\b(?:replacing|deleting|striking|substituting)\b.{0,60}?\blines? 1 through\b.{0,120}?\bfollowing:\s*[\"“]?\s*(?=To [a-z]|A BILL|A RESOLUTION|AN ACT|Proposing |$)", re.I)
# What introduces a substitute or an amendment, and what the House or Senate then did with it
READ = re.compile(r"The following (?P<who>[\w ]*?)\s*\b(?P<kind>substitute|amendment)s?\b.{0,200}? (?:was|were) (?:again )?read\b(?:,? and (?P<fate>\w+))?", re.I)
OFFERED = re.compile(r"(?P<who>.{3,700}?) (?P<how>offered|filed|offers|offer) the following (?P<kind>substitute|amendment)s? ?(?:#\s?(?P<num>\w+))?")
OTHERS = re.compile(r"The (?P<who>House|Senate) (?P<kind>substitute|amendment)s? (?:was|were) as follows")
REPORT = re.compile(r"The (?P<kind>Conference Committee Report) was as follows|The following (?P<kind2>report of the Committee of Conference) was read", re.I)
MOTION = re.compile(r"\bas amended by the following (?P<kind>amendment)")
DONE = re.compile(r"\b(?:the|The|and)\b(?P<who>[^.;]{0,80}?)\b(?P<kind>substitute|amendment)\b ?(?:#\s?(?P<num>\w+))?[^.;]{0,160}? (?:was|were) (?P<fate>adopted|lost|withdrawn|not adopted|ruled|not germane)\b")


def whole(P: list, n: int) -> str:
    """The caption that starts in paragraph n; it can run over a page end."""
    t = P[n][1]
    for _, x in P[n + 1:n + 5]:
        if re.search(r"other purposes\b", t) or HEAD.match(x) or re.match(r"(?:BE IT|The report|The following|On the|By (?:replac|delet|insert|strik))", x) or len(t) > 60 and not ACT.match(t) and not re.search(r"[,;]$|\b(?:the|of|to|and|for|a|in|by|AN ACT)$", t):
            break
        t = f"{t} {x}"
    m = re.search(r"\bother purposes\b\W?", t)          # a caption's last words
    return t[:m.end()] if m else t


def text_voted_on(P: list, a: int, b: int, ch: str) -> tuple[str, bool]:
    """(caption, True) of the substitute or amendment before the chamber at paragraph b, if it has its own; otherwise (the caption under the bill's
    heading at paragraph a, False). A text that was withdrawn, lost or only filed does not count."""
    base, offers, moved = "", [], -9
    for n in range(a, min(b, len(P))):
        t = P[n][1]
        m = READ.match(t) if ch == "h" else OFFERED.match(t) or OTHERS.match(t)
        r, q = REPORT.match(t), MOTION.search(t)
        if m or r or q:
            g = (m or r or q).groupdict()
            fate = {"adopted": "in", "withdrawn": "out", "lost": "out", "ruled": "out"}.get((g.get("fate") or "").lower(), "")
            # A text from the other chamber, a conference report and an amendment in the motion itself are what the vote is on.
            other = bool(r or q) or bool(re.search(r"\b(?:Senate)\b" if ch == "h" else r"^The House\b|^House$", g.get("who") or ""))
            offers.append({"kind": "amendment" if g.get("kind") == "amendment" else "substitute", "num": g.get("num") or "", "fate": "out" if g.get("how") == "filed" else fate, "other": other, "cap": ""})
            if m and n - moved < 4:          # "moved that the Senate agree … as amended by the following amendment:", "Senator Dixon … offered the following amendment #1:"
                offers[-1]["other"], offers[-1]["fate"] = True, ""
            if q and not (m or r):
                moved = n
                continue
        for x in re.findall(r"as amended by amendment #\s?(\w+)", t):
            for o in offers:
                if o["kind"] == "amendment" and o["num"] == x:
                    o["fate"] = "in"
        if re.search(r"\bmoved that the (?:House|Senate) agree\b.{0,200}\bas amended\b", t) and not q:          # "… agree to the House substitute to SB 17 as amended by the Senate"
            for o in offers:
                o["fate"] = o["fate"] or "in"
        d = None if m else DONE.search(t) if len(t) < 700 else None
        if d:
            mine = [o for o in offers if o["kind"] == d.group("kind") and (o["num"] == (d.group("num") or "") or not d.group("num"))]
            mine = [o for o in mine if not o["fate"]] or mine
            if mine:
                mine[-1]["fate"] = "in" if d.group("fate") == "adopted" else "out"
        if n + 1 < b and re.search(r"\blines? 1 through\b[^:]{0,80}$", t) and re.match(r"(?:with )?the following:", P[n + 1][1]):          # the introduction runs over a page end
            t = f"{t} {P[n + 1][1]}"
        w = WHOLE.search(t)
        if w and offers and not re.match(r"Amend (?:the )?(?:\w+ ){0,3}amendment\b", t):
            c = (whole(P, n) if t == P[n][1] else t)[w.end():] if t[w.end():] else whole(P, n + 1) if n + 1 < b and re.match(r"[\"“]?(?:To [a-z]|A BILL|A RESOLUTION|AN ACT|Proposing )", P[n + 1][1]) else ""
            if len(c) > 40:
                offers[-1]["cap"] = c
        elif OPENING.match(t) and n > a:
            c = whole(P, n)
            if len(c) > 40 and offers:
                offers[-1]["cap"] = c
            elif len(c) > 40:
                base = c
        elif m and re.search(r"\bA BILL TO BE ENTITLED\b", t):          # run together with the sentence before it
            offers[-1]["cap"] = whole(P, n)[t.index("A BILL TO BE"):]
    good = [o for o in offers if o["cap"] and (o["fate"] == "in" or not o["fate"] and (o["kind"] == "substitute" or o["other"]))]
    return (good[-1]["cap"], True) if good else (base, False)


# ---- how a vote is named on the page: (what was voted on, outcome)

def agreeing(text: str, ch: str) -> str:
    """'the Senate substitute, as amended by the House, to HB 1' -> 'Agreeing to Senate substitute with House changes'."""
    here, there = ("House", "Senate") if ch == "h" else ("Senate", "House")
    t = re.split(r"\bto (?:HB|SB|HR|SR)\b", text)[0]
    m = re.search(rf"\b{there}(?:'s)? (substitute|amendments?)\b", t)          # the first one: "the Senate amendment to the House amendment to the Senate substitute"
    what = m.group(1) if m else "amendment"
    return f"Agreeing to {there} {what}" + (f" with {here} changes" if re.search(rf"\bas amended\b|amended by (?:the )?{here}\b", text) else "")


def passage(q: str, result: str, key: str = "") -> tuple[str, str]:
    """A vote on passing a bill or adopting a resolution."""
    act = "Adoption of the resolution" if re.search(r"\badoption\b", q) or key[1:2] == "R" else "Passage"
    lost = bool(re.search(r"\bfailed to receive\b|\b(?:was|were) lost\b", result))
    more = []
    if re.search(r"\bby substitute\b", q + " " + result):
        act += " by substitute"
    elif re.search(r"\bas amended\b", result):
        act += " as amended"
    if re.search(r"\breconsideration\b", result):
        more.append("after reconsideration")
    if "two-thirds" in result:
        more.append("two-thirds needed")
    return act + (f" ({', '.join(more)})" if more else ""), "Failed" if lost else "Passed"


class Journal:
    """One Journal, read once: its lines, paragraphs, the bills taken up, and its roll calls."""

    def __init__(self, pages: list[str], ch: str, names: set[str]):
        self.ch = ch
        self.L = lines_of(pages)
        self.P = paragraphs(self.L, 0, len(self.L))
        self.at = [k for k, _ in self.P]
        self.taken = taken_up(self.P)
        self.heads = [n for n, _ in self.taken]
        self.rolls = roll_calls(self.L, tokens(names))

    def captions(self) -> dict:
        """{bill: the caption under its first heading in this Journal}, for the chamber's own bills: their text as introduced."""
        out: dict = {}
        for n, (_, t) in enumerate(self.P[:-1]):
            m = HEAD.match(t)
            if not m or key_of(m)[0].lower() != self.ch or key_of(m) in out or not re.match(r"A (?:BILL|RESOLUTION)\b", self.P[n + 1][1]):
                continue
            c = self.P[n + 1][1]
            for _, x in self.P[n + 2:n + 5]:          # a caption can run over a page end
                if re.search(r"other purposes\W*$", c) or HEAD.match(x) or not re.match(r"[a-z(\"]", x):
                    break
                c = f"{c} {x}"
            out[key_of(m)] = c
        return out

    def para(self, line: int) -> int:
        return bisect.bisect_right(self.at, line) - 1

    def describe(self, r: dict) -> dict:
        """{bills, act, res, cap} for a roll call; {skip} for one that is not about a bill; {why} if it can't be told."""
        after = [t for _, t in paragraphs(self.L, r["end"], r["end"] + 90)][:6] if r["Y"] is not None else []
        if not after:
            return {"skip": "election of officers"}
        n = self.para(r["at"])
        out = (self.house if self.ch == "h" else self.senate)(r, n, after)
        if out.get("bills") == []:
            return {"why": "the Journal’s wording does not make clear which bill it was about"}
        if out.get("res") in ("Failed", "Rejected") and r["Y"] > r["N"] and "two-thirds" not in out["act"]:
            out["act"] += " (more than a simple majority needed)"          # bills need a majority of all the seats, some questions two-thirds
        return out

    def votes(self) -> list[dict]:
        """Every roll call with its description. A motion to reconsider a whole local calendar names no bills: they are
        the ones voted on again next, or else the last calendar that failed."""
        out = [r | self.describe(r) for r in self.rolls]
        for i, v in enumerate(out):          # "C" has no key in the Journal; it counts as excused if the Journal says so and the senator has not voted since
            for x in [x for c, x in v["names"] if c == "C"]:
                voted = max((r["at"] for r in out[:i] if r["day"] == v["day"] and any(y == x and c in ("Y", "N") for c, y in r["names"])), default=-1)
                said = " ".join(t for k, t in self.P[:self.para(v["at"])] if self.L[k][2] == v["day"] and k > voted)
                if re.search(rf"\bSenator {re.escape(x.split(',')[0])} was excused\b", said):
                    v["names"] = [("E" if (c, y) == ("C", x) else c, y) for c, y in v["names"]]
        for i, v in enumerate(out):
            if v.get("local"):
                failed = [x["bills"] for x in out[:i] if x.get("res") == "Failed" and len(x.get("bills", [])) > 1]
                again = out[i + 1]["bills"] if i + 1 < len(out) and len(out[i + 1].get("bills", [])) > 1 else None
                v["bills"] = again if again and again in failed else failed[-1] if failed else []
                if not v["bills"]:
                    v["why"] = "the Journal’s wording does not make clear which bills it was about"
        return out

    def heading(self, n: int) -> tuple[int, str]:
        """The bill last taken up before paragraph n."""
        k = bisect.bisect_left(self.heads, n)
        return self.taken[k - 1] if k else (n, "")

    def one(self, key: str, n: int) -> dict:
        """{bills, cap} for a vote on one bill, with its caption if it is the last one taken up before the vote."""
        a, k = self.heading(n)
        if k == key and not HEAD.match(self.P[a][1]):          # taken from the table, without its heading
            a = max((x for x, y in self.taken if y == key and x < a and self.L[self.at[x]][2] == self.L[self.at[a]][2]), default=a)
        if k != key:          # a local calendar lists the bill by its sponsors, without the usual heading: "SB 331 Dixon of the 45th … BARROW COUNTY"
            a = next((i for i in range(n - 1, a, -1) if (g := ENTRY.match(self.P[i][1])) and key_of(g) == key and re.match(r"A (?:BILL|RESOLUTION)\b", self.P[i + 1][1])), n)
        cap, own = text_voted_on(self.P, a, n, self.ch)
        return {"bills": [key] if key else [], "cap": cap, "own": own}

    # ------------------------------------------------ the House

    def house(self, r: dict, n: int, after: list[str]) -> dict:
        m = re.match(r"On (.+?),? the ayes were:? \d+,? nays \d+\.?\s*(.*)", after[0])
        if not m:
            return {"why": "the sentence with the vote’s totals is worded in a new way"}
        q, res = m.group(1), m.group(2)
        for t in after[1:4]:
            if HEAD.match(t) or re.match(r"(?:Representative|The following|By unanimous|Under the|The Speaker)\b", t):
                break
            res = f"{res} {t}".strip()
        if re.search(r"dispensing with|considering the measures", q):
            return {"skip": q}
        since = self.para(r["since"])
        if re.search(r"\b(?:Bills|Resolutions)\b", q):
            kind = "R" if "Resolutions" in q else "B"
            bills = list(dict.fromkeys(k for a, k in self.taken if since < a < n and k[1] == kind and self.L[self.at[a]][2] == r["day"]))
            return {"bills": bills} | self.together(q, res, bills)
        key = self.heading(n)[1]
        if re.match(r"the (?:passage|adoption) of the (?:Bill|Resolution)\b", q):
            act, won = passage(q, res, key)
            return self.one(key, n) | {"act": act, "res": won}
        if q == "the adoption of the amendment":
            g = re.search(r"\bamendment\b.*? was (adopted|lost)\b", res)
            if not g:
                return {"why": "the result of the vote on the amendment is worded in a new way"}
            by = next((re.findall(r"(?:Representatives?|and|,) (?:the )?([A-Z][\w'’. -]+?) of the \d+", t) for _, t in reversed(self.P[since + 1:n]) if re.search(r"\boffers? the following amendment", t)), [])
            return self.one(key, n) | {"act": "Amendment" + (f" ({listed(by)})" if by else ""), "res": "Adopted" if g.group(1) == "adopted" else "Rejected"}
        if q.startswith("the agreement to"):
            return self.one(key, n) | {"act": agreeing(q, "h"), "res": "Agreed to" if "has agreed" in res else "Rejected"}
        if q != "the motion":
            return {"why": f"the question “{q}” is new to this page"}
        a = next((k for k in range(n, since, -1) if re.search(r"\bmoved that\b", self.P[k][1])), n)
        motion = self.P[a][1]
        motion = motion[motion.rfind("moved that"):]
        won = bool(re.search(r"\bprevailed\b", res))
        if not won and "lost" not in res:
            return {"why": "the Journal does not say whether the motion passed"}
        keys = keys_in(motion)
        if re.search(r"\bthe following\b.*:$", motion):          # the bills' headings are printed after the motion
            keys = [key_of(HEAD.match(t)) for _, t in self.P[a + 1:n] if HEAD.match(t)]
        many = "s" if len(keys) > 1 else ""
        if not keys and "reconsider" in motion and "Local Calendar" in motion:
            return {"local": True, "bills": ["?"], "act": "Motion to reconsider the failed vote on the Local Calendar", "res": "Agreed to" if won else "Failed"}
        one = self.one(keys[0] if len(keys) == 1 else "", n) | {"bills": keys}
        if "the House agree to" in motion:
            return one | {"act": agreeing(motion.split("agree to", 1)[1], "h"), "res": "Agreed to" if won else "Rejected"}
        if "report of the Committee of Conference" in motion:
            return one | {"act": "Conference report", "res": "Adopted" if won else "Rejected"}
        yes = {"res": "Agreed to" if won else "Failed"}
        kind = "resolution" if keys and all(k[1] == "R" for k in keys) else "bill"
        if "voted on separately" in motion:
            return one | {"act": f"Motion to vote on the {kind}{many} separately from the Local Calendar"} | yes
        g = re.search(r"\brecommitted to the (.*?Committee on .+?):?$", motion)
        if g:
            return one | {"act": f"Motion to move the {kind}{many} to the {g.group(1)}"} | yes
        if "reconsider its action in failing" in motion:
            return one | {"act": f"Motion to reconsider the failed vote on the {kind}{many}"} | yes
        if "override" in motion and "table" in motion:
            return one | {"act": "Motion to table (set aside) the motion to override the Governor’s veto"} | yes
        if "upon the table" in motion:
            return one | {"act": f"Motion to table (set aside) the {kind}{many}"} | yes
        g = re.search(r"immediately transmitted to the (\w+)", motion)
        if g:
            return one | {"act": f"Motion to send the {kind}{many} to the {g.group(1)} immediately"} | yes
        return {"why": "the motion is worded in a new way"}

    def together(self, q: str, res: str, bills: list) -> dict:
        """One House roll call applied to several bills. Their outcomes can differ, because some need two-thirds."""
        name = label
        act = "Passage" if "passage" in q else "Adoption of the resolutions"
        if "agreement" in q:
            act += " and agreeing to Senate changes"
        lost = re.findall(r"((?:(?:HB|SB|HR|SR)\s*\d+(?:\s?EX)?(?:,? and |, )?)+)\s*,? having failed to receive", res)
        if lost:
            failed = [k for x in lost for k in keys_in(x)]
            rest = [k for k in bills if k not in failed]
            some = f"{listed([name(k) for k in failed])} failed. {listed([name(k) for k in rest])} {'were approved' if 'agreement' in q else 'passed'}" if rest else ""
            return {"act": act + " (some needed more than a simple majority)", "res": "Mixed result", "note": f"The bills had different outcomes. {some}.", "failed": failed} if rest else {"act": act, "res": "Failed"}
        if re.search(r"having failed to receive", res):
            return {"act": act, "res": "Failed"}
        return {"act": act, "res": "Passed"}

    # ------------------------------------------------ the Senate

    def senate(self, r: dict, n: int, after: list[str]) -> dict:
        m = re.match(r"On (.+?),? the yeas were:? \d+,? nays:? \d+[;,.]?\s*(.*)", after[0])
        if not m:
            return {"why": "the sentence with the vote’s totals is worded in a new way"}
        q, res = m.group(1), m.group(2)
        for t in after[1:6]:
            if re.fullmatch(r"(?:Senator .{3,60}|The President(?: Pro Tempore)?) (?:assumed|resumed) the Chair\.", t):
                continue
            if res and res.endswith(".") and not re.search(r"\bexcept (?:HB|SB|HR|SR)", res) or HEAD.match(t):
                break
            if res.endswith(".") and not re.match(r"(?:HB|SB|HR|SR) ?\d", t):
                break
            res = f"{res} {t}".strip()
            if res.endswith(".") and not re.search(r"\bexcept (?:HB|SB|HR|SR)", res):
                break
        res = re.split(r"\.\s+(?:The following|SENATE RULES|Senator)\b|\s+SENATE RULES CALENDAR", res)[0]
        key = self.heading(n)[1]
        if re.match(r"the adoption of (?:the )?(?:\w+ )?amendment\b", q):
            g = re.search(r"\bthe (.+?) amendment\s?(?:#\s?(\w+))?(.*)$", res, re.I)
            if not g:
                return {"why": "the result of the vote on the amendment is worded in a new way"}
            num = g.group(2) or ""
            to = re.search(r"\bto (?:the )?amendment(?: #\s?(\w+))?", g.group(3), re.I)
            act = f"Amendment{' ' + num if num else ''} ({g.group(1)})" + (" to " + (f"amendment {to.group(1)}" if to.group(1) else "another amendment") if to else "")
            if re.search(r"\b(?:adopted|lost) as amended\b|\bas amended was (?:adopted|lost)\b", res) or re.search(r"\bas amended\b", q):
                act += ", as amended"
            return self.about(key, n, r) | {"act": act, "res": "Adopted" if re.search(r"\bwas adopted\b", g.group(3)) else "Rejected"}
        if re.search(r"\b(?:passage|adoption)\b", q):
            if re.search(r"\bCalendar\b", res):
                return self.calendar(n, r, res)
            keys = keys_in(res.split("having")[0])
            if not keys and re.search(r"the resolution was (?:adopted|lost)", res):
                keys = [key]
            h = self.heading(n)[0]          # a defeat is announced without "by substitute" or "as amended"
            said = next((t for _, t in reversed(self.P[h:n]) if t.startswith("The report of the committee")), "") if "failed to receive" in res else ""
            act, won = passage(q, f"{res} {' by substitute' if 'by substitute' in said else ' as amended' if said.endswith('as amended.') else ''}", (keys or [""])[0])
            if not keys or not re.search(r"\b(?:passed|adopted|lost)\b", res):
                return {"why": "the Journal does not name the bill with the result"}
            return self.one(keys[0], n) | {"bills": keys, "act": act, "res": won}
        if not re.match(r"the .*?motion\b", q) and q != "the question":
            return {"why": f"the question “{q}” is new to this page"}
        return self.senate_motion(q, res, n, r)

    def senate_motion(self, q: str, res: str, n: int, r: dict) -> dict:
        won = bool(re.search(r"\bprevailed\b", res)) and not re.search(r"\bmotion (?:was )?lost\b", res)
        yes = {"res": "Agreed to" if won else "Failed"}
        if re.search(r"\bconfirmed\b|ruling of the Chair|\badjourn|Senate Rules? \d.*suspended|appointments? with one roll call|previous motion was not", res) or "adjourn" in q:
            return {"skip": res[:120]}
        keys = keys_in(res)
        many = "s" if len(keys) > 1 else ""
        kind = "resolution" if keys and all(k[1] == "R" for k in keys) else "bill"
        one = (self.one(keys[0], n) if len(keys) == 1 else {}) | {"bills": keys}
        g = re.search(r"\bthe Senate (?:agreed|did not agree) to (the House .+)", res)
        if g:
            return one | {"act": agreeing(g.group(1), "s"), "res": "Agreed to" if won else "Rejected"}
        if "Conference Committee Report" in res:
            return one | {"act": "Conference report", "res": "Adopted" if won else "Rejected"}
        g = re.search(r"\breceded from its (\w+)", res)
        if g:
            return one | {"act": f"Withdrawing Senate {g.group(1)}", "res": "Agreed to" if won else "Rejected"}
        here = self.about(self.heading(n)[1], n, r)
        if re.search(r"previous question was|debate was (?:not )?resolved", res):
            return here | {"act": "Motion to end debate"} | yes
        g = re.search(r"reconsider the Senate's action in (\w+) the (\w+) amendment ?#? ?(\w+)?", res, re.I) or re.search(r"the (adoption) of (?:the )?(\w+ )?amendment ?#? ?(\w+)? was not reconsidered", res)
        if g:
            return here | {"act": f"Motion to reconsider the vote on amendment {g.group(3) or ''}".rstrip()} | yes
        if "reconsider the resolution of debate" in res:
            return one | {"act": "Motion to reconsider ending debate"} | yes
        if "legislation on the Local Consent Calendar was reconsidered" in res:
            return {"local": True, "bills": ["?"], "act": "Motion to reconsider the failed vote on the Local Consent Calendar"} | yes
        if "reconsidered" in res:
            return one | {"act": f"Motion to reconsider the vote on the {kind}{many}"} | yes
        g = re.search(r"immediately transmit(?:ted)?\b.*?\bto the (House|Governor)", res)
        if g:
            return one | {"act": f"Motion to send the {kind}{many} to the {g.group(1)} immediately" + (" (two-thirds needed)" if "two-thirds" in res else "")} | yes
        if "engrossed" in res:
            return one | {"act": f"Motion to engross the {kind}{many} (no floor amendments)"} | yes
        if "taken from the Table" in res:
            return one | {"act": f"Motion to take the {kind}{many} from the table"} | yes
        if re.search(r"placed on the Table|\btabled\b", res):
            return one | {"act": f"Motion to table (set aside) the {kind}{many}"} | yes
        g = re.search(r"\bcommitted to the Senate (Committee on .+?)\.?$", res)
        if g:
            return one | {"act": f"Motion to send the {kind} to the {g.group(1)}"} | yes
        if "not printed" in res:
            return one | {"act": "Motion to have the House amendment printed"} | yes
        return {"why": "the motion is worded in a new way"}

    def about(self, key: str, n: int, r: dict) -> dict:
        """The bill of an amendment or a motion to end debate. The Journal's heading says which bill was before the Senate;
        the next sentence that names a bill with a result must agree."""
        k = bisect.bisect_left(self.heads, n)
        stop = self.heads[k] if k < len(self.heads) else len(self.P)
        nxt = ""
        for _, t in self.P[self.para(r["end"]):stop]:
            g = re.search(rf"\b{BILL},? having (?:received|failed)|agree(?:d)? to the House .{{0,90}}? to {BILL}|\band {BILL} was (?:not )?(?:placed|committed|engrossed)", t)
            if g:
                nxt = keys_in(g.group(0))[0]
                break
        return self.one(key, n) if not nxt or nxt == key else self.one(nxt, n) | {"differs": [key, nxt]}

    def calendar(self, n: int, r: dict, res: str) -> dict:
        """One Senate roll call on all the bills of a consent calendar, listed above it."""
        a = next((k for k in range(n, self.para(r["since"]), -1) if re.search(r"\bas listed on the\b.*\bCalendar\b", self.P[k][1])), None)
        if a is None:
            return {"why": "the list of bills on the consent calendar was not found"}
        def entries(a: int) -> list[str]:
            found = [ENTRY.match(x[0]) or re.match(rf"\s*{BILL}\s*$", x[0]) for x in self.L[self.at[a]:r["at"]]]
            return list(dict.fromkeys(key_of(g) for g in found if g))

        bills = entries(a)
        if not bills:          # an objection was read between the calendar and the vote
            a = next((k for k in range(a, self.para(r["since"]), -1) if re.match(r"SENATE (?:LOCAL )?CONSENT CALENDAR", self.P[k][1])), a)
            bills = entries(a)
        moved = re.findall(rf"({BILL}) was removed from the Senate", " ".join(t for _, t in self.P[self.para(r["since"]):n]))
        bills = [k for k in bills if k not in {keys_in(x[0])[0] for x in moved}]
        act, won = passage("the adoption" if re.search(r"\badopted\b", res) else "the passage", re.sub(r"\bby substitute\b", "", res))
        kind = "Consent Calendar" if not re.search(r"\bLocal\b", res) else "Local Consent Calendar"
        return {"bills": bills, "act": act.replace("Adoption of the resolution", "Adoption of the resolutions") + f", {kind}", "res": won,
                "except": keys_in(" ".join(re.findall(r"\bexcept (.+?), having", res)))}


def label(key: str) -> str:
    g = re.fullmatch(r"(HB|SB|HR|SR)(\d+)(EX)?", key)
    return f"{g.group(1)} {g.group(2)}{g.group(3) or ''}" if g else key


def listed(x: list[str]) -> str:
    return x[0] if len(x) == 1 else f"{', '.join(x[:-1])} and {x[-1]}" if x else ""
