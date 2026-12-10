"""Connecticut legislator portraits from the four legislative caucus websites.

Never requests anything on cga.ct.gov (its robots.txt disallows /legpics/,
/images/ and /asp/menu/).  Everything here comes from the caucus sites, whose
robots.txt files were checked on 2026-12-10:

  www.housedems.ct.gov      Disallow: /wp-admin/ (admin-ajax allowed)
  www.cthousegop.com        Disallow: /api/
  senatedems.ct.gov         Disallow: /wp-admin/ (admin-ajax allowed)
  ctsenaterepublicans.com   (nothing disallowed)

Pages read for a full refresh (current membership: 102 D + 49 R House,
25 D + 11 R Senate):

  House Democrats    /find/ (one page: CT_REPS JSON = district, name, photo)
                     + member page only for a rep with no list photo
  House Republicans  /caucus-members (name, district, page link; no photos)
                     + each member page /<slug> for the headshot   (1 + 49)
  Senate Democrats   /senators (name, photo; no district numbers)
                     + each member page /senator/<slug>/ for the district,
                       read from its "Senate-Districts_<n>.pdf" map link  (1 + 25)
  Senate Republicans /senators/ (name, photo) + /district/ (map_data JSON with
                     each senator's district number)                     (2)

Entries: {"ch": "h"|"s", "d": "<n>", "name", "photo", "source", "page", "kind"}
where kind is "headshot", "cutout" (House GOP circle cut-out headshot) or
"hero" (a banner crop used only when no headshot exists; check it by eye).
"""

import html
import json
import re
import unicodedata
import urllib.parse
from html.parser import HTMLParser


HD_LIST = "https://www.housedems.ct.gov/find/"
HR_LIST = "https://www.cthousegop.com/caucus-members"
SD_LIST = "https://senatedems.ct.gov/senators"
SR_LIST = "https://ctsenaterepublicans.com/senators/"
SR_DISTRICTS = "https://ctsenaterepublicans.com/district/"
LISTS = [HD_LIST, HR_LIST, SD_LIST, SR_LIST, SR_DISTRICTS]

SRC_HD = "House Democrats"
SRC_HR = "House Republicans"
SRC_SD = "Senate Democrats"
SRC_SR = "Senate Republicans"


# ---------------------------------------------------------------- helpers

def _d(x):
    """District number as a string without leading zeros."""
    return str(int(str(x).strip()))


def _clean_url(u, base=None):
    """Absolute, safely quoted URL ("/./" removed, spaces encoded)."""
    if not u:
        return None
    u = html.unescape(u.strip())
    if base:
        u = urllib.parse.urljoin(base, u)
    p = urllib.parse.urlsplit(u)
    path = re.sub(r"/(\./)+", "/", p.path)
    path = urllib.parse.quote(urllib.parse.unquote(path), safe="/()!*'-._~,+")
    return urllib.parse.urlunsplit((p.scheme, p.netloc, path, p.query, ""))


def _text(s):
    s = re.sub(r"<[^>]+>", " ", s)
    return re.sub(r"\s+", " ", html.unescape(s)).strip()


def _strip_title(name):
    name = html.unescape(name).replace(" ", " ").strip()
    name = re.sub(r"^(State\s+)?(Representative|Senator|Rep\.|Sen\.)\s+", "", name)
    return re.sub(r"\s+", " ", name).strip()


def norm(s):
    """Lowercase ASCII letters only (accents, spaces, hyphens, apostrophes dropped)."""
    s = unicodedata.normalize("NFKD", html.unescape(s or ""))
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"[^a-z]", "", s.lower())


class _Imgs(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.imgs = []

    def handle_starttag(self, tag, attrs):
        if tag == "img":
            self.imgs.append({k.lower(): (v or "") for k, v in attrs})


def _imgs(page):
    p = _Imgs()
    p.feed(page)
    return p.imgs


def _wp_width(url):
    """Width from a WordPress size suffix (-218x300.jpg), else None."""
    m = re.search(r"-(\d+)x(\d+)\.\w+$", url or "")
    return int(m.group(1)) if m else None


# ---------------------------------------------------------------- House Democrats

def parse_housedems(page, url=HD_LIST):
    """/find/ page: the CT_REPS JSON object (district -> name, photo, page)."""
    m = re.search(r"const\s+CT_REPS\s*=\s*(\{.*?\})\s*;\s*\n", page, re.S)
    if not m:
        raise ValueError("House Democrats: CT_REPS not found on " + url)
    out = []
    for key, v in json.loads(m.group(1)).items():
        out.append({
            "ch": "h",
            "d": _d(v.get("num") or key),
            "name": _strip_title(v.get("name", "")),
            "photo": _clean_url(v.get("photo") or None, url),
            "source": SRC_HD,
            "page": _clean_url(v.get("url"), url),
            "kind": "headshot",
        })
    return out


def parse_housedems_member(page, url):
    """Member page fallback: card photo, else the largest hero image if its
    file name carries the member's last name (a banner crop: kind "hero")."""
    name = re.search(r'class="rp-card-name-bare">([^<]+)<', page)
    name = _strip_title(name.group(1)) if name else ""
    dist = re.search(r'class="rp-card-district">\s*District\s+(\d+)', page)
    entry = {"ch": "h", "d": _d(dist.group(1)) if dist else None, "name": name,
             "photo": None, "source": SRC_HD, "page": url, "kind": "headshot"}
    imgs = _imgs(page)
    for im in imgs:
        if "rp-card-photo" in im.get("class", "") and im.get("src"):
            entry["photo"] = _clean_url(im["src"], url)
            return entry
    last = norm(name.split()[-1]) if name else ""
    for im in imgs:
        if "rp-hero-bg" not in im.get("class", ""):
            continue
        cands = [(0, im.get("src", ""))]
        for part in im.get("srcset", "").split(","):
            bits = part.split()
            if len(bits) == 2 and bits[1].endswith("w"):
                cands.append((int(bits[1][:-1]), bits[0]))
        w, src = max(cands)
        if last and last in norm(src.rsplit("/", 1)[-1]):
            entry["photo"] = _clean_url(src, url)
            entry["kind"] = "hero"
    return entry


# ---------------------------------------------------------------- House Republicans

def parse_housegop_list(page, url=HR_LIST):
    """/caucus-members table: name, district and member page (no photos)."""
    out = []
    for row in re.findall(r"<tr[^>]*>(.*?)</tr>", page, re.S):
        cells = re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)
        if len(cells) < 2:
            continue
        a = re.search(r'<a[^>]*href="([^"]+)"[^>]*>(.*?)</a>', cells[0], re.S)
        dist = _text(cells[1])
        if not a or not dist.isdigit():
            continue
        out.append({"ch": "h", "d": _d(dist), "name": _strip_title(_text(a.group(2))),
                    "photo": None, "source": SRC_HR,
                    "page": _clean_url(a.group(1), url), "kind": "cutout"})
    return out


def parse_housegop_member(page, url):
    """Member page headshot: the high-priority profile <img> (alt = member name,
    a 500x500 circle cut-out). Falls back to the JSON-LD Person image."""
    for im in _imgs(page):
        src, alt = im.get("src", ""), im.get("alt", "")
        if im.get("fetchpriority", "").lower() != "high" or not src:
            continue
        if "banner" in alt.lower() or "web-template" in src or alt.startswith("Connecticut House"):
            continue
        return {"photo": _clean_url(src, url), "alt": alt}
    for blob in re.findall(r'<script[^>]*application/ld\+json[^>]*>(.*?)</script>', page, re.S):
        try:
            j = json.loads(blob)
        except ValueError:
            continue
        if isinstance(j, dict) and j.get("@type") == "Person":
            img = j.get("image") or ""
            if img.startswith("http") and "REPLACE" not in img:
                return {"photo": _clean_url(img, url), "alt": j.get("name", "")}
    return None


# ---------------------------------------------------------------- Senate Democrats

def parse_senatedems_list(page, url=SD_LIST):
    """/senators: photo + name + member page for each senator (no district)."""
    out, seen = [], set()
    for m in re.finditer(
            r'<a href="(https://senatedems\.ct\.gov/senator/[a-z0-9-]+/?)">\s*<img src="([^"]+)" alt="([^"]*)"',
            page):
        link = _clean_url(m.group(1), url)
        if link in seen:
            continue
        seen.add(link)
        out.append({"ch": "s", "d": None, "name": _strip_title(m.group(3)),
                    "photo": _clean_url(m.group(2), url), "source": SRC_SD,
                    "page": link, "kind": "headshot"})
    return out


def parse_senatedems_member(page, url):
    """District number from the member page's district-map link
    (wp-content/uploads/.../Senate-Districts_<n>.pdf)."""
    ds = set(re.findall(r"Senate-Districts?_0*(\d+)\.pdf", page))
    if len(ds) == 1:
        return _d(ds.pop())
    m = re.findall(r"\b(\d{1,2})(?:st|nd|rd|th)\s+(?:Senate\s+)?District", _text(page))
    return _d(m[0]) if len(set(m)) == 1 else None


# ---------------------------------------------------------------- Senate Republicans

def parse_senategop_list(page, url=SR_LIST):
    """/senators/: each senator-card's background image, title and page link."""
    out = []
    for card in re.split(r'<div class=senator-card\b', page)[1:]:
        bg = re.search(r"background:url\(([^)]+)\)", card)
        title = re.search(r"<h3[^>]*>(.*?)</h3>", card, re.S)
        link = re.search(r'href="(https://ctsenaterepublicans\.com/senators/[a-z0-9-]+/)"', card)
        if not (bg and title and link):
            continue
        out.append({"ch": "s", "d": None, "name": _strip_title(_text(title.group(1))),
                    "photo": _clean_url(bg.group(1).strip("'\""), url), "source": SRC_SR,
                    "page": _clean_url(link.group(1), url), "kind": "headshot"})
    return out


def parse_senategop_districts(page, url=SR_DISTRICTS):
    """/district/: map_data JSON -> {member page URL: district}."""
    m = re.search(r"var\s+map_data\s*=\s*(\{.*?\})\s*;", page, re.S)
    if not m:
        raise ValueError("Senate Republicans: map_data not found on " + url)
    data = json.loads(m.group(1))
    out = {}
    for e in data.get("data", []):
        slug = (e.get("senator") or {}).get("post_name")
        if slug and str(e.get("district_number", "")).strip().isdigit():
            out["https://ctsenaterepublicans.com/senators/%s/" % slug] = _d(e["district_number"])
    for e in data.get("detailed_data", []):
        if e.get("link") and str(e.get("district", "")).strip().isdigit():
            out.setdefault(_clean_url(e["link"]), _d(e["district"]))
    return out


# ---------------------------------------------------------------- combine

def photos(get, hero_fallback=True, problems=None):
    """{(ch, d): entry} for every seat with a portrait on a caucus site.

    get(url) -> page text; it must keep >= 3 s between requests to one host
    (state_ct.Run.caucus_get does).  problems, if a list, collects notes on members
    that were dropped (no photo, no district, duplicate seat)."""
    problems = problems if problems is not None else []
    out = {}

    def page(url):
        """A member's own page, or "" if it could not be read (that member is tried again on the next run). The list
        pages are read with get() directly, so a site that is down stops the whole step."""
        try:
            return get(url)
        except Exception as ex:          # noqa: BLE001 - any failure of one page
            problems.append("page not read: %s (%s)" % (url, type(ex).__name__))
            return ""

    def add(e):
        if not e.get("photo"):
            problems.append("no photo: %s %s %s (%s)" % (e["ch"], e["d"], e["name"], e["source"]))
            return
        if not e.get("d"):
            problems.append("no district: %s (%s)" % (e["name"], e["source"]))
            return
        key = (e["ch"], e["d"])
        if key in out:
            problems.append("duplicate seat %s: %s / %s" % (key, out[key]["name"], e["name"]))
            return
        out[key] = e

    # House Democrats: one page
    for e in parse_housedems(get(HD_LIST), HD_LIST):
        if not e["photo"] and hero_fallback and e["page"]:
            m = parse_housedems_member(page(e["page"]), e["page"])
            if m["photo"]:
                e["photo"], e["kind"] = m["photo"], m["kind"]
        add(e)

    # House Republicans: list + member pages
    for e in parse_housegop_list(get(HR_LIST), HR_LIST):
        m = parse_housegop_member(page(e["page"]), e["page"])
        if m:
            e["photo"] = m["photo"]
        add(e)

    # Senate Democrats: list + member pages (district)
    for e in parse_senatedems_list(get(SD_LIST), SD_LIST):
        e["d"] = parse_senatedems_member(page(e["page"]), e["page"])
        add(e)

    # Senate Republicans: list + district map page
    dists = parse_senategop_districts(get(SR_DISTRICTS), SR_DISTRICTS)
    for e in parse_senategop_list(get(SR_LIST), SR_LIST):
        e["d"] = dists.get(e["page"])
        add(e)
    return out
