"""One-time look at Indiana's data service: prints samples of public records, saves and publishes nothing."""
import collections, io, json
from iga_client import get, ApiError
from pypdf import PdfReader


def show(label, x, n=1800):
    print(f"\n===== {label}\n{json.dumps(x)[:n]}", flush=True)


def attempt(label, path, n=1800):
    try:
        x = get(path); show(label, x, n); return x
    except ApiError as e:
        print(f"\n===== {label}: {e}", flush=True)


for y in ("2025", "2026", "2027"):
    attempt(f"{y} root", f"/{y}", 900)
rolls = {}
for y in ("2025", "2025ss1", "2026", "2026ss1", "2027"):
    try:
        d = get(f"/{y}/rollcalls")
    except ApiError as e:
        print(f"\n===== {y} rollcalls: {e}"); continue
    it = d.get("items") or []; rolls[y] = it
    print(f"\n===== {y} rollcalls: keys {list(d)}, itemCount {d.get('itemCount')}, items {len(it)}")
    print(collections.Counter((r["chamber"].get("name"), r.get("type")) for r in it))
    print("fields", collections.Counter(k for r in it for k in r)); print(json.dumps(it[:2])[:900])
    nums = collections.defaultdict(list)
    for r in it: nums[r["chamber"].get("name")].append(int(r["rollcall_number"]))
    for c, l in nums.items(): print(c, "numbers", min(l), "to", max(l), "count", len(l), "twice", [n for n, k in collections.Counter(l).items() if k > 1][:20], "missing", [n for n in range(1, max(l) + 1) if n not in set(l)][:60])
seen = collections.Counter()
for y in ("2026", "2025"):
    for r in rolls.get(y, []):
        k = (y, r["chamber"].get("name"), r.get("type"), r["target"][:2])
        if seen[k] >= (2 if r.get("type") == "BILL" and r["target"][:2] in ("SB", "HB") else 1): continue
        seen[k] += 1
        try:
            d = get(r["link"])
            if seen[k] == 1: show(f"{y} detail {r['target']}", d, 900)
            link = (d.get("rollcall") or d).get("pdfDownloadLink") or r["link"] + "?format=pdf"
            b = get(link, "application/pdf"); p = PdfReader(io.BytesIO(b))
            print(f"\n##### {y} {k} {r['target']} no. {r['rollcall_number']} {r['results']} | {len(b)} bytes, {len(p.pages)} page(s), locked {p.is_encrypted}, pictures {[len(x.images) for x in p.pages]}")
            for x in p.pages: print(x.extract_text()[:3500]); print("--- layout"); print(x.extract_text(extraction_mode="layout")[:3500])
        except ApiError as e: print("error", k, e)
        except Exception as e: print("error", k, type(e).__name__)
for y in ("2025", "2026", "2027"):
    try: d = get(f"/{y}/legislators")
    except ApiError as e: print(f"\n===== {y} legislators: {e}"); continue
    it = d.get("items") or []; print(f"\n===== {y} legislators {list(d)} {len(it)}", collections.Counter((x.get("position_title"), x.get("partyid")) for x in it)); print([(x.get("firstname"), x.get("lastname"), x["link"].rsplit("/", 1)[-1]) for x in it])
    if it: attempt("one member", it[0]["link"], 1500)
for y in ("2025", "2026"):
    for b in ("hb1001", "sb0001"):
        attempt(f"{y} {b}", f"/{y}/bills/{b}", 6000); attempt(f"{y} {b} actions", f"/{y}/bills/{b}/actions", 6000)
x = attempt("subjects", "/2026/subjects", 900)
if x and x.get("items"): attempt("one subject", x["items"][0]["link"], 900)
x = attempt("acts", "/2026/acts", 1200); attempt("bill actions", "/2026/bill-actions", 1500); attempt("journals", "/2026/journals", 900)
