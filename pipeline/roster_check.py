"""Compare each page's members with the official member list, after every update.

A state's reader hands over the list exactly as it read it: listed(run, "h", [(district, name), ...]), only the people
serving now. check() then looks for anyone who is on the list but not on the page, on the page but not on the list, shown
in another seat, or shown twice; for a record that changed from one person to another; and for names written backwards.

Why: in December 2026 Maine's list began to give names surname first, and 30 representatives were shown twice; and New
Hampshire's page showed Lucius Parshall in the seat Christine Parshall had won, because both have the same last name.

What it finds is reported like any other problem. The words "Please check" make alerts.py send an email the same day.
"""
from __future__ import annotations

import re
import unicodedata

SHOWN = 4          # differences spelled out in one message
EMPTY = 0.05       # share of a chamber's seats with no member on the page that is worth a note

SUFFIX = {"jr", "sr", "ii", "iii", "iv", "v", "md", "phd", "esq", "do", "rn", "dds", "dvm", "cpa", "jd", "dr", "rep", "sen", "del"}
AFTER_COMMA = re.compile(r"(?:Jr|Sr|Esq|PhD|EdD|PharmD|[A-Z]{1,4}|(?:[A-Z][a-z]{0,3}\.){2,4})\.?")          # 'III', 'M.D.', 'Ph.D.', 'MD', 'Esq.'
NICKNAMES = [set(g.split()) for g in (
    "william bill billy will liam", "robert bob bobby rob robbie bert", "richard rick dick rich ricky", "james jim jimmy jamie",
    "john jack johnny jon", "jonathan jon", "margaret peggy meg maggie marge", "edward ed eddie ted ned", "theodore ted teddy theo",
    "charles charlie chuck chip", "elizabeth liz beth betsy betty libby lisa eliza", "katherine catherine kathryn kathy cathy kate katie kay kit",
    "thomas tom tommy", "michael mike mickey", "joseph joe joey", "anthony tony", "patricia pat patty tricia trish", "patrick pat",
    "susan sue susie", "deborah debra deb debbie", "barbara barb", "henry hank harry", "harold hal harry", "lawrence laurence larry",
    "francis frank", "franklin frank", "andrew drew andy", "alexander alex sandy", "stephen steven steve", "daniel dan danny",
    "eugene gene", "gerald jerry", "jerome jerry", "frederick fred", "alfred al fred", "albert al bert", "allen al", "nathaniel nate nat",
    "samuel sam", "samantha sam", "victoria vicki vicky tori", "virginia ginny", "dorothy dot dottie", "martha marty", "martin marty",
    "mary molly polly", "judith judy", "sandra sandy", "cynthia cindy", "pamela pam", "christine christina chris tina", "christopher chris kit",
    "gregory greg", "kenneth ken", "donald don", "ronald ron", "raymond ray", "walter walt", "peter pete", "philip phillip phil",
    "matthew matt", "benjamin ben", "abigail abby", "rebecca becky", "jacqueline jackie", "leonard len lenny leo", "ernest ernie",
    "suzanne sue", "constance connie", "eleanor ellie nora", "ellen nell", "helen nell", "teresa theresa terry tess", "terrence terence terry")]


def listed(run, ch: str | None = None, rows=()) -> None:
    """A reader's official list for one chamber, as read today. Called without a chamber when the list is not compared
    today on purpose (it is read weekly, or it already shows the next term's members)."""
    if getattr(run, "official", None) is None:
        run.official = {}
    if ch:
        run.official[ch] = [(str(d), re.sub(r"\s+", " ", str(name)).strip()) for d, name in rows]


# ---------------------------------------------------------------- names

def words(name: str) -> list[str]:
    """'Bernard, Sue' and 'Sue Bernard' -> the same words; suffixes, titles and accents do not count."""
    t = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode().lower()
    t = re.sub(r"\b([a-z])\.(?=[a-z]\.)", r"\1", re.sub(r"['’`]", "", t))          # 'M.D.' -> 'md.'
    return [w for w in re.findall(r"[a-z]+", t) if w not in SUFFIX]


def same_given(a: list[str], b: list[str]) -> bool:
    """Can these first and middle names be one person's? 'Pete' and 'Peter', 'Bill' and 'William', 'R.' and 'Rick' can."""
    if not a or not b:
        return True          # a list that gives only surnames
    full = [(p, q) for p in a for q in b if len(p) > 1 and len(q) > 1]
    if any(p == q or min(len(p), len(q)) > 2 and (p.startswith(q) or q.startswith(p)) or any(p in g and q in g for g in NICKNAMES) for p, q in full):
        return True
    return any(p[0] == q[0] for p in a for q in b if 1 in (len(p), len(q)))


def same_person(name: str, last: str, other: str) -> bool:
    """Is the member called `name` (surname `last`) the person the list calls `other`?"""
    a, b, sur = words(name), words(other), set(words(last)) or set(words(name)[-1:])
    if not sur & set(b):
        return False
    return same_given([w for w in a if w not in sur], [w for w in b if w not in sur])


# ---------------------------------------------------------------- the check

def seat(cfg: dict, ch: str, d: str) -> str:
    """'House of Representatives District 3'; 'House of Representatives, Cheshire 8'"""
    d = re.sub(r"\b0+(?=[0-9])", "", str(d))
    return cfg["chambers"][ch]["name"] + (f" District {d}" if d[:1].isdigit() else f", {d}")


def plain(name: str) -> str:
    """'Parshall, Christine' -> 'Christine Parshall'"""
    last, comma, first = (x.strip() for x in name.partition(","))
    return f"{first} {last}" if comma and not AFTER_COMMA.fullmatch(first) else name


def pair_up(rows: list, people: list) -> tuple[list, list]:
    """Take away everyone who is in the same seat on the list and on the page; what is left does not agree."""
    rows, people = list(rows), list(people)
    exact = lambda m, n: sorted(words(m["name"])) == sorted(words(n))  # noqa: E731
    for test in (exact, lambda m, n: same_person(m["name"], m.get("last", ""), n)):
        for r in list(rows):
            m = next((m for m in people if str(m.get("d")) == r[0] and test(m, r[1])), None)
            if m:
                rows.remove(r)
                people.remove(m)
    return rows, people


def compare(cfg: dict, ch: str, rows: list, people: list) -> list[str]:
    """One chamber: the differences between the official list and the members shown as serving now."""
    out = []
    missing, extra = pair_up(rows, people)
    for r in list(missing):
        m = next((m for m in extra if same_person(m["name"], m.get("last", ""), r[1])), None)
        if m:
            out.append(f"{m['name']} is shown in {seat(cfg, ch, m.get('d', ''))}, but the list has them in {seat(cfg, ch, r[0])}")
            missing.remove(r)
            extra.remove(m)
    for d, name in missing:
        out.append(f"{plain(name)} ({seat(cfg, ch, d)}) is on the list but not on the page")
    for m in extra:
        twin = next((x for x in people if x is not m and x not in extra and sorted(words(x["name"])) == sorted(words(m["name"]))), None)
        out.append(f"{m['name']} is shown twice, in {seat(cfg, ch, m.get('d', ''))} and {seat(cfg, ch, twin.get('d', ''))}; the list has them only in the second"
                   if twin and str(twin.get("d")) != str(m.get("d")) else
                   f"{m['name']} is shown twice in {seat(cfg, ch, m.get('d', ''))}" if twin else
                   f"{m['name']} ({seat(cfg, ch, m.get('d', ''))}) is on the page but not on the list")
    return out


def by_hand(mod, m: dict) -> bool:
    """Did someone enter this member's last day by hand (CHANGES or PAST in the state's reader)? Then a list that still
    names them is only late."""
    text = repr(getattr(mod, "CHANGES", "")) + repr(getattr(mod, "PAST", ""))
    return bool(m.get("left")) and m["left"] in text and any(str(x) in text for x in (m.get("code"), m.get("pid"), m.get("last")) if x)


def check(mod, run, before: list, after: list, today: str) -> list[str]:
    """What is wrong with a state's members after today's update, in plain words (an empty list: nothing).

    before and after: the members saved before and after the update."""
    cfg, official = mod.CONFIG, getattr(run, "official", None)
    said = " ".join(run.problems)          # what the reader reported itself is not said again
    now = [m for m in after if m.get("current")]
    out, differ = [], []
    if official is None:
        if not run.problems:
            out.append("the members were not compared with the official list, because the reader did not hand it over")
        official = {}
    for ch, rows in official.items():
        gone = [m for m in after if m.get("ch") == ch and not m.get("current") and by_hand(mod, m)]
        rows = [r for r in rows if not any(str(m.get("d")) == r[0] and same_person(m["name"], m.get("last", ""), r[1]) for m in gone)
                or any(str(m.get("d")) == r[0] and m.get("ch") == ch and same_person(m["name"], m.get("last", ""), r[1]) for m in now)]
        # a member who dropped off the list today is kept one more day by some readers, in case the list was incomplete
        people = [m for m in now if m.get("ch") == ch and m.get("missing") != today]
        differ += [x for x in compare(cfg, ch, rows, people)]
    differ = [x for x in differ if not any(m["name"] in x and m["name"] in said for m in after)]
    if differ:
        out.append("the page and the official member list do not agree: " + "; ".join(differ[:SHOWN])
                   + (f"; and {len(differ) - SHOWN} more" if len(differ) > SHOWN else "") + ". Please check")
    # One record that was one person and is now another: the first one's votes would show under the second one's name.
    old = {m["id"]: m for m in before}
    swapped = []
    for m in now:
        o = old.get(m["id"])
        if o and o["name"] != m["name"]:
            sur = set(words(o.get("last", ""))) | set(words(m.get("last", "")))
            if not same_given([w for w in words(o["name"]) if w not in sur], [w for w in words(m["name"]) if w not in sur]):
                swapped.append(f"{o['name']} is now called {m['name']} ({seat(cfg, m['ch'], m.get('d', ''))})")
    if swapped:
        out.append("a member’s record changed names: " + "; ".join(swapped[:SHOWN]) + (f"; and {len(swapped) - SHOWN} more" if len(swapped) > SHOWN else "")
                   + ". If these are two people, the first one’s votes are shown under the second one’s name. Please check")
    for ch, c in cfg["chambers"].items():
        people = [m for m in now if m.get("ch") == ch]
        back = [m["name"] for m in people if "," in m["name"] and not AFTER_COMMA.fullmatch(m["name"].rsplit(",", 1)[1].strip())]
        if len(back) > 2:
            out.append(f"{len(back)} {c['name']} names look backwards, such as “{back[0]}”. Please check")
        if len(people) > c["seats"]:
            out.append(f"the page shows {len(people)} {c['name']} members, more than the {c['seats']} seats. Please check")
        elif c["seats"] - len(people) > max(3, c["seats"] * EMPTY):          # an email only if it lasts (see alerts.py)
            out.append(f"the page shows only {len(people)} members for the {c['seats']} {c['name']} seats")
    return out


def congress(members: list) -> list[str]:
    """The members of Congress come from one list with one entry each; this looks for a seat with too many people."""
    out, seats = [], {}
    for m in members:
        seats.setdefault((m["ch"], m["st"], m.get("d") if m["ch"] == "h" else ""), []).append(m["name"])
    for (ch, st, d), names in sorted(seats.items(), key=str):
        if len(names) > (1 if ch == "h" else 2):
            out.append(f"{len(names)} members are listed for {'House seat ' + st + '-' + str(d) if ch == 'h' else 'the Senate seats of ' + st}: {', '.join(names)}. Please check")
    return out[:SHOWN]
