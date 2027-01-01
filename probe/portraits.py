"""One-time slow reading of the 150 members' official portraits from Indiana's data service, to build and check the page. Prints only counts."""
import io, json
from pathlib import Path
from iga_client import get, ApiError
from PIL import Image

OUT = Path("harvest"); OUT.mkdir(); bad, info, kinds = [], {}, {}
for m in get("/2027/legislators")["items"]:
    uid = m["link"].rsplit("/", 1)[-1]
    try:
        b = get(m["link"] + "?format=jpeg", "image/jpeg")
    except ApiError as e:
        bad.append((uid, str(e))); print("failed", uid, e, flush=True)
        if len(bad) >= 5 and len(bad) > len(info): break
        continue
    (OUT / f"{uid}.bin").write_bytes(b)
    try:
        im = Image.open(io.BytesIO(b)); ex = {k: str(v)[:200] for k, v in im.getexif().items() if k in (270, 315, 33432)}
        iptc = {k: str(v)[:200] for k, v in (im.info.get("photoshop") or {}).items() if k == 1028}
        info[uid] = {"fmt": im.format, "size": im.size, "bytes": len(b), "exif": ex, "iptc": iptc}
    except Exception as e:
        info[uid] = {"bytes": len(b), "start": b[:60].decode("latin1"), "why": type(e).__name__}
    kinds[info[uid].get("fmt", "not a picture")] = kinds.get(info[uid].get("fmt", "not a picture"), 0) + 1
(OUT / "info.json").write_text(json.dumps({"info": info, "bad": bad}))
print(kinds, len(bad), "failed")
