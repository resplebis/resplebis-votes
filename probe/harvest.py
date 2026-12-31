"""One-time slow reading of public records from Indiana's data service, for building and testing the reader. Prints only counts."""
import io, json, re, sys, time
from pathlib import Path
from iga_client import get, ApiError
from pypdf import PdfReader

OUT = Path("harvest"); T0 = time.monotonic(); LIMIT = 165 * 60; bad = []


def put(name, x):
    p = OUT / name; p.parent.mkdir(parents=True, exist_ok=True); p.write_text(json.dumps(x, ensure_ascii=False), encoding="utf8")


def take(name, path):
    if time.monotonic() - T0 > LIMIT: return None
    try:
        x = get(path); put(name, x); return x
    except ApiError as e:
        bad.append((name, str(e))); print("failed", name, e, flush=True)
        if "HTTP 401" in str(e) or "HTTP 403" in str(e): stop()
        return None


def pdf(name, path):
    if time.monotonic() - T0 > LIMIT: return
    try:
        b = get(path, "application/pdf"); p = PdfReader(io.BytesIO(b))
        put(name, {"bytes": len(b), "locked": p.is_encrypted, "pages": len(p.pages), "plain": [x.extract_text() for x in p.pages],
                   **({"layout": [x.extract_text(extraction_mode="layout") for x in p.pages]} if name.startswith("r/") else {})})
    except ApiError as e:
        bad.append((name, str(e))); print("failed", name, e, flush=True)
        if "HTTP 401" in str(e) or "HTTP 403" in str(e): stop()
    except Exception as e:
        bad.append((name, type(e).__name__)); print("failed", name, type(e).__name__, flush=True)


def stop():
    if len([1 for _, e in bad if "HTTP 401" in e or "HTTP 403" in e]) >= 3:
        put("bad.json", bad); print("refused three times: stopping"); sys.exit(0)


def say(t): print(f"{(time.monotonic() - T0) / 60:.0f} min: {t}", flush=True)


YEARS = ("2026", "2025", "2027"); lists = {}
for y in YEARS:
    for k in ("rollcalls", "bill-actions", "bills", "legislators", "subjects"):
        x = take(f"{y}/{k}.json", f"/{y}/{k}"); lists[y, k] = (x or {}).get("items") or []
        say(f"{y} {k}: {len(lists[y, k])} of {(x or {}).get('itemCount', (x or {}).get('total_count'))}")
    for c in ("house", "senate"):
        x = take(f"{y}/journals-{c}.json", f"/{y}/chambers/{c}/journals"); lists[y, "j" + c] = (x or {}).get("items") or []
        say(f"{y} {c} journals: {len(lists[y, 'j' + c])}")
for y in YEARS:
    for m in lists[y, "legislators"]: take(f"{y}/m/{m['link'].rsplit('/', 1)[-1]}.json", m["link"])
    say(f"{y} members read")
for y in YEARS:
    for r in lists[y, "rollcalls"]: pdf(f"r/{y}-{r['chamber']['name'][0]}-{r['rollcall_number']}.json", r["link"] + "?format=pdf")
    say(f"{y} votes read")
    for b in sorted({r["target"].split(".")[0].lower() for r in lists[y, "rollcalls"]}): take(f"{y}/b/{b}.json", f"/{y}/bills/{b}")
    say(f"{y} bills read")
for y in YEARS:
    for c in ("house", "senate"):
        for j in lists[y, "j" + c]:
            if j.get("pdfDownloadLink"): pdf(f"j/{y}-{c}-{j.get('date')}-{j['link'].rsplit('/', 1)[-1]}.json", j["pdfDownloadLink"])
    say(f"{y} journals read")
for y in ("2026", "2025", "2027"):
    for n, s in enumerate(lists[y, "subjects"]): take(f"{y}/s/{n}.json", s["link"])
    say(f"{y} subjects read")
put("bad.json", bad); say(f"done, {len(bad)} failed")
