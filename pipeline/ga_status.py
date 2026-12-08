"""Reads the Georgia House's and Senate's "composite status" reports: one PDF per chamber and year that lists every bill with its
official short name and the dates of each step. The text has no separators, so it is read by its position on the page."""
from __future__ import annotations

import io
import re

SECTION = {"House Bills": "HB", "House Resolutions": "HR", "Senate Bills": "SB", "Senate Resolutions": "SR"}
# Column headings, in the House's and the Senate's reports -> what they are called here
COLUMN = {"PASSED/ADOPTED": "passed", "LOST": "lost", "RECONSIDERED": "reconsidered", "AGREED TO": "agreed", "AMEND/SUB AGREED TO": "agreed",
          "REPORT ADOPTED": "conference", "CONFERENCE COMMITTEE ADOPTED": "conference", "SENT TO GOVERNOR": "sent",
          "DATE SIGNED BY GOVERNOR": "signed", "SIGNED BY GOVERNOR": "signed", "ACT/VETO NUMBER": "act"}


def words(page) -> list[tuple[float, float, str]]:
    """[(y, x, text)], top to bottom."""
    out = []

    def see(text, cm, tm, _font, _size):
        if text.strip():
            out.append((tm[5] * cm[3] + cm[5], tm[4] * cm[0] + cm[4], re.sub(r"\s+", " ", text).strip()))
    page.extract_text(visitor_text=see)
    return sorted(out, key=lambda w: (-w[0], w[1]))


def read(raw: bytes) -> dict:
    """{'HB144': {'title', 'notes', 'h': {step: ['3/3', …]}, 's': {…}}}. A report that looks different gives {}."""
    from pypdf import PdfReader
    bills: dict = {}
    for page in PdfReader(io.BytesIO(raw)).pages:
        W = words(page)
        kind = next((SECTION[t] for _, _, t in W if t in SECTION), None)
        heads = [(y, x, COLUMN[t]) for y, x, t in W if t in COLUMN]
        if not kind or not heads:
            continue
        top = min(y for y, _, _ in heads)
        cols = [(x, name) for _, x, name in heads]          # passed and lost come twice: the second time after a reconsideration
        body = [w for w in W if w[0] < top - 2]
        numbers = [(y, t) for y, x, t in body if x < 20 and re.fullmatch(r"\d{1,4}", t)]
        own = "h" if kind[0] == "H" else "s"
        # A bill's rows start at its own chamber's letter and run to the next bill's. The number is centered beside them.
        letters = [(y, t) for y, x, t in body if 196 < x < 204 and t in ("H", "S")]
        starts = [y for y, t in letters if t.lower() == own]
        for i, y0 in enumerate(starts):
            y1 = starts[i + 1] if i + 1 < len(starts) else -1
            mine = [w for w in body if y1 + 2 < w[0] <= y0 + 2]
            num = [t for y, t in numbers if y1 + 2 < y <= y0 + 2]
            if len(num) != 1:
                continue
            b = bills.setdefault(f"{kind}{num[0]}", {"title": "", "notes": "", "h": {}, "s": {}})
            b["title"] = " ".join(t for _, x, t in mine if 22 < x < 160)
            b["notes"] = " ".join(t for _, x, t in mine if 160 <= x < 169 and re.match(r"\S.*(\s|/)", t) and len(t) > 12)
            other = next((y for y, t in letters if y1 + 2 < y < y0 - 2 and t.lower() != own), y1)
            for y, x, t in mine:
                if x < 204 or not re.fullmatch(r"\d{1,2}/\d{1,2}|V?\d{1,4}|V", t):
                    continue
                x0, name = min(cols, key=lambda c: abs(c[0] - 2 - x))
                if abs(x0 - 2 - x) < 7:
                    ch = own if y > other + 2 else {"h": "s", "s": "h"}[own]
                    b[ch].setdefault(name, []).append(t)
    return bills
