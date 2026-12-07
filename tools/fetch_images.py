#!/usr/bin/env python3
"""Dog photo tool: search / auto / pick / drop / reuse / sheet / --selftest (stdlib only).

Run as: /opt/homebrew/bin/python3 -I tools/fetch_images.py <subcommand> ...
Downloads go into a fresh mkdtemp dir outside the repo and are only handled by ffmpeg, cwebp and Apple Vision.
Optional env var PEXELS_API_KEY enables Pexels. It is only ever sent as a request header, never stored.
"""
import argparse
import hashlib
import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOOLS = ROOT / "tools"
UA = "dog-sounds-storage-tools/1.0"
CACHE = Path(tempfile.gettempdir()) / "dog-sounds-image-cache"
MAX_DOWNLOAD = 15_000_000
MAX_BYTES = 40960
SIDE = 320
MIN_SHORT_SIDE = 400
DHASH_NEAR = 8
DOG_LABELS = set("dog canine australian_shepherd beagle bulldog chihuahua collie corgi dachshund dalmatian german_shepherd "
                 "greyhound hound husky irish_wolfhound jack_russell_terrier malamute mastiff poodle pug retriever rottweiler "
                 "schnauzer setter sheepdog spaniel terrier".split())  # never prairie_dog or hotdog
CAT_LABELS = {"cat", "adult_cat", "kitten", "feline", "bobcat"}
WILD_CANIDS = {"coyote_wolf", "fox"}
PEOPLE = {"people", "adult", "child", "baby", "person", "crowd"}
COMMONS_OK = {"CC0": "CC0", "Public domain": "PDM", "CC BY 2.0": "CC-BY-2.0", "CC BY 2.5": "CC-BY-2.5",
              "CC BY 3.0": "CC-BY-3.0", "CC BY 4.0": "CC-BY-4.0"}
BY_VERSIONS = {"2.0", "2.5", "3.0", "4.0"}
TIER_OF = {"CC0": 1, "PDM": 1, "Unsplash": 2, "Pexels": 2}  # every CC-BY-* is tier 3
_last_call = [0.0]
_vision_bin = [None]


class Skip(Exception):
    pass


class NetSkip(Skip):
    """Network trouble, not the photo's fault: does not count as a try."""


def tier_of(lic):
    return TIER_OF.get(lic, 3)


# ---------- licences ----------

def lic_openverse(lic, ver):
    lic = (lic or "").lower()
    if lic == "cc0":
        return "CC0"
    if lic == "pdm":
        return "PDM"
    if lic == "by" and ver in BY_VERSIONS:
        return f"CC-BY-{ver}"
    return None  # by-sa, by-nc, by-nd, by-nc-sa, unknown


def lic_commons(short, restrictions):
    if (restrictions or "").strip():
        return None
    return COMMONS_OK.get((short or "").strip())


def strip_html(s):
    return html.unescape(re.sub(r"<[^>]+>", "", s or "")).strip()


def unsplash_ok(item):
    raw = (item.get("urls") or {}).get("raw", "")
    return (not item.get("plus") and not item.get("premium") and not item.get("sponsorship")
            and urllib.parse.urlparse(raw).hostname == "images.unsplash.com")


# ---------- http ----------

class _HttpsRedirect(urllib.request.HTTPRedirectHandler):
    """Redirects stay on https, and the API key (Authorization) never leaves its host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new = urllib.parse.urlparse(newurl)
        if new.scheme != "https":
            raise Skip("redirect to non-https")
        r = super().redirect_request(req, fp, code, msg, headers, newurl)
        if r is not None and new.hostname != urllib.parse.urlparse(req.full_url).hostname:
            r.remove_header("Authorization")
        return r


_opener = urllib.request.build_opener(_HttpsRedirect)


def http(url, headers=None, limit=MAX_DOWNLOAD, wait=False):
    if wait:
        gap = 1.0 - (time.time() - _last_call[0])
        if gap > 0:
            time.sleep(gap)
        _last_call[0] = time.time()
    if urllib.parse.urlparse(url).scheme != "https":
        raise Skip("not https")
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*", **(headers or {})})
    for attempt in (0, 1):
        try:
            with _opener.open(req, timeout=30) as r:
                data = r.read(limit + 1)
            break
        except urllib.error.HTTPError as e:
            if e.code == 429 and attempt == 0:
                time.sleep(8)  # back off once, then give up on this candidate
                continue
            raise NetSkip(f"HTTP {e.code}") from e
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise NetSkip(str(e)) from e
    if len(data) > limit:
        raise Skip("too large")
    return data


def write_json(path, data, pretty=False):
    """Write via a tmp file + os.replace so a parallel reader never sees half a file."""
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    text = json.dumps(data, ensure_ascii=False, indent=2) + "\n" if pretty else json.dumps(data)
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def read_json(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def api_json(url, headers=None):
    """GET json with a per-url on-disk cache so packs that share terms do not repeat calls."""
    CACHE.mkdir(exist_ok=True)
    f = CACHE / (hashlib.sha1(url.encode()).hexdigest() + ".json")
    data = read_json(f, None)
    if data is not None:
        return data
    data = json.loads(http(url, headers, limit=5_000_000, wait=True))
    write_json(f, data)
    return data


def remember(cands):
    f = CACHE / "candidates.json"
    CACHE.mkdir(exist_ok=True)
    known = read_json(f, {})
    known.update({c["key"]: c for c in cands})
    write_json(f, known)  # ponytail: last writer wins between parallel runs; a lost key just means "search again"


def recall(key):
    return read_json(CACHE / "candidates.json", {}).get(key)


# ---------- providers: each returns a list of candidate dicts ----------

def cand(provider, pid, lic, author, title, landing, dl, w, h, tags=""):
    return {"key": f"{provider}:{pid}", "provider": provider, "license": lic, "author": author, "title": title,
            "landing": landing, "download": dl, "width": w or 0, "height": h or 0, "tags": tags}


def search_openverse(q, tier, page=1):
    lic = "cc0,pdm" if tier == 1 else "by"
    url = ("https://api.openverse.org/v1/images/?" + urllib.parse.urlencode(
        {"q": q, "license": lic, "category": "photograph", "mature": "false", "page_size": 20, "page": page}))
    out = []
    for r in api_json(url).get("results", []):
        lc = lic_openverse(r.get("license"), r.get("license_version"))
        if not lc or tier_of(lc) != tier or not r.get("url"):
            continue
        author = (r.get("creator") or "").strip()
        if not author:
            if tier == 3:
                continue
            author = "Openverse"
        tags = " ".join(t["name"] for t in r.get("tags") or [])
        out.append(cand("openverse", r["id"], lc, author, r.get("title") or f"Photo by {author}",
                        r.get("foreign_landing_url") or "", r["url"], r.get("width"), r.get("height"), tags))
    return out


def search_commons(q, tier, page=1):
    url = ("https://commons.wikimedia.org/w/api.php?" + urllib.parse.urlencode({
        "action": "query", "format": "json", "generator": "search", "gsrsearch": f"filetype:bitmap {q} -drawing",
        "gsrnamespace": 6, "gsrlimit": 20, "gsroffset": (page - 1) * 20, "prop": "imageinfo",
        "iiprop": "url|size|mime|extmetadata", "iiurlwidth": 1280,
        "iiextmetadatafilter": "LicenseShortName|Artist|Restrictions|ImageDescription"}))
    out = []
    for p in (api_json(url).get("query", {}).get("pages", {})).values():
        info = (p.get("imageinfo") or [{}])[0]
        md = info.get("extmetadata") or {}
        v = lambda k: (md.get(k) or {}).get("value", "")
        lc = lic_commons(v("LicenseShortName"), v("Restrictions"))
        if not lc or tier_of(lc) != tier or info.get("mime") not in ("image/jpeg", "image/png"):
            continue
        author = strip_html(v("Artist"))
        if not author:
            if tier == 3:
                continue
            author = "Wikimedia Commons"
        title = re.sub(r"^File:|\.\w+$", "", p.get("title", ""))
        out.append(cand("commons", p["pageid"], lc, author[:80], title, info.get("descriptionurl", ""),
                        info.get("thumburl") or info.get("url"), info.get("width"), info.get("height"),
                        strip_html(v("ImageDescription"))[:200]))
    return out


def search_unsplash(q, tier, page=1):
    if tier != 2:
        return []
    url = "https://unsplash.com/napi/search/photos?" + urllib.parse.urlencode({"query": q, "per_page": 20, "page": page})
    out = []
    for r in api_json(url).get("results", []):
        if not unsplash_ok(r):
            continue
        author = (r.get("user") or {}).get("name") or ""
        title = r.get("alt_description") or r.get("description") or f"Photo by {author}"
        out.append(cand("unsplash", r["id"], "Unsplash", author, title[:120], (r.get("links") or {}).get("html", ""),
                        r["urls"]["raw"] + "&fm=jpg&q=80&w=1080", r.get("width"), r.get("height"), title))
    return out


def search_pexels(q, tier, page=1):
    key = os.environ.get("PEXELS_API_KEY")
    if tier != 2 or not key:
        return []
    url = "https://api.pexels.com/v1/search?" + urllib.parse.urlencode({"query": q, "per_page": 20, "page": page})
    out = []
    for r in api_json(url, {"Authorization": key}).get("photos", []):
        title = r.get("alt") or f"Photo by {r.get('photographer')}"
        out.append(cand("pexels", r["id"], "Pexels", r.get("photographer") or "", title[:120], r.get("url", ""),
                        r["src"]["original"] + "?auto=compress&cs=tinysrgb&w=1080", r.get("width"), r.get("height"), title))
    return [c for c in out if c["author"]]


PROVIDERS = [search_openverse, search_commons, search_unsplash, search_pexels]


def search(q, tier, page=1):
    out = []
    for fn in PROVIDERS:
        try:
            out += fn(q, tier, page)
        except Skip as e:
            print(f"  ({fn.__name__} {e})", file=sys.stderr)
    remember(out)
    return out


# ---------- image handling ----------

def sniff(data):
    if data[:3] == b"\xff\xd8\xff":
        return "jpg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def dhash_bits(raw72):
    bits = 0
    for y in range(8):
        for x in range(8):
            bits = (bits << 1) | (1 if raw72[y * 9 + x] < raw72[y * 9 + x + 1] else 0)
    return bits


def ham(a, b):
    return bin(a ^ b).count("1")


def dhash_file(path):
    r = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-vf", "scale=9:8:flags=area,format=gray",
                        "-frames:v", "1", "-f", "rawvideo", "-"], capture_output=True)
    if len(r.stdout) != 72:
        raise Skip("dhash failed")
    return dhash_bits(r.stdout)


def square_crop(w, h, box=None):
    """Return (x, y, side). box = Vision box (x, y, bw, bh), normalised, origin bottom-left."""
    short = min(w, h)
    if not box:
        return (w - short) // 2, (h - short) // 2, short
    cx, cy = (box[0] + box[2] / 2) * w, (1 - box[1] - box[3] / 2) * h
    side = int(min(short, max(MIN_SHORT_SIDE, max(box[2] * w, box[3] * h) * 1.4)))
    x = int(min(max(cx - side / 2, 0), w - side))
    y = int(min(max(cy - side / 2, 0), h - side))
    return x, y, side


def vision_bin():
    if not _vision_bin[0]:
        d = Path(tempfile.mkdtemp(prefix="vision-bin-"))
        r = subprocess.run(["swiftc", "-O", str(TOOLS / "vision.swift"), "-o", str(d / "vision")], capture_output=True, text=True)
        if r.returncode != 0:
            sys.exit("swiftc failed:\n" + r.stderr[-800:])
        _vision_bin[0] = d / "vision"
    return _vision_bin[0]


def parse_vision(stdout):
    """First JSON line of vision.swift output; Skip when it trapped (empty) or reported an error."""
    try:
        v = json.loads(stdout.splitlines()[0])
    except (IndexError, json.JSONDecodeError) as e:
        raise Skip("vision failed") from e
    if "error" in v:
        raise Skip("vision: " + str(v["error"]))
    return v


def vision(path):
    r = subprocess.run([str(vision_bin()), str(path)], capture_output=True, text=True)
    return parse_vision(r.stdout)


def vision_verdict(v, expect, require_dog=True):
    """Return None when the photo passes, otherwise the reason it fails.

    expect = extra Vision ids allowed on top of DOG_LABELS (["coyote_wolf"] for bigdogs).
    require_dog=False (attention pack only) skips just the "no dog" rule.
    """
    if min(v["width"], v["height"]) < MIN_SHORT_SIDE:
        return f"too small {v['width']}x{v['height']}"
    if v["faces"] > 0:
        return "human face"
    lab = {l["id"]: l["conf"] for l in v["labels"]}
    if any(lab.get(p, 0) >= 0.3 for p in PEOPLE):
        return "people label"
    if lab.get("illustrations", 0) >= 0.5 or lab.get("art", 0) >= 0.4:
        return "illustration or artwork"
    if any(len(t.strip()) >= 3 for t in v["text"]):
        return "text: " + "|".join(v["text"])[:40]
    if any(lab.get(c, 0) >= 0.3 for c in CAT_LABELS) or any(a["label"] == "Cat" and a["conf"] >= 0.5 for a in v["animals"]):
        return "cat in the photo"
    if any(lab.get(w, 0) >= 0.5 and lab.get(w, 0) > lab.get("dog", 0) for w in WILD_CANIDS - set(expect)):
        return "wild canid, not a dog"
    dog_animal = any(a["label"] == "Dog" and a["conf"] >= 0.5 for a in v["animals"])
    if require_dog and not dog_animal and not any(lab.get(e, 0) >= 0.3 for e in DOG_LABELS | set(expect)):
        return "no dog"
    return None


def cwebp(png, out):
    for q in ("78", "70", "62"):
        subprocess.run(["cwebp", "-quiet", "-q", q, "-m", "6", "-metadata", "none", str(png), "-o", str(out)],
                       capture_output=True, check=True)
        if out.stat().st_size <= MAX_BYTES:
            return
    raise Skip("over 40 KB")


# ---------- pack json ----------

def pack_file(pack):
    return ROOT / "packs" / f"{pack}.json"


def load_pack(pack):
    return json.loads(pack_file(pack).read_text(encoding="utf-8"))


def save_pack(pack, data):
    write_json(pack_file(pack), data, pretty=True)


def target_obj(data, target):
    if target == "cover":
        return data
    for s in data["sounds"]:
        if s["id"] == target:
            return s
    raise SystemExit(f"no sound {target} in pack {data['id']}")


def image_path(pack, target):
    return ROOT / ("images/covers/%s.webp" % pack if target == "cover" else f"images/{pack}/{target}.webp")


def image_rel(pack, target):
    return image_path(pack, target).relative_to(ROOT).as_posix()


def set_image(data, target, rel, credit, reuse_of=None):
    obj = target_obj(data, target)
    obj.pop("image", None), obj.pop("image_credit", None), obj.pop("image_reuse_of", None)
    add = {"image": rel, "image_credit": credit}
    if reuse_of:
        add["image_reuse_of"] = reuse_of
    if target == "cover":  # keep "sounds" last
        sounds = obj.pop("sounds")
        obj.update(add)
        obj["sounds"] = sounds
    else:
        obj.update(add)


def all_photos():
    """(pack, target, order, obj) for every photo in the repo."""
    for f in sorted((ROOT / "packs").glob("*.json")):
        d = json.loads(f.read_text(encoding="utf-8"))
        if d.get("image"):
            yield d["id"], "cover", d["order"], d
        for s in d["sounds"]:
            if s.get("image"):
                yield d["id"], s["id"], d["order"], s


def used_urls():
    return {o["image_credit"]["source_url"] for _, _, _, o in all_photos()}


def rejected(tools=None):
    """Union of every per-pack tools/rejected/<pack>.txt."""
    out = set()
    for f in sorted(((tools or TOOLS) / "rejected").glob("*.txt")):
        out |= {l.strip() for l in f.read_text(encoding="utf-8").splitlines() if l.strip()}
    return out


def existing_hashes(skip=None):
    out = {}
    for p in sorted((ROOT / "images").rglob("*.webp")):
        if p != skip:
            out[p] = dhash_file(p)
    return out


# ---------- the pipeline for one candidate ----------

def process(pack, target, c, expect, hashes, require_dog=True):
    try:
        return _process(pack, target, c, expect, hashes, require_dog)
    except subprocess.CalledProcessError as e:
        raise Skip(f"{Path(str(e.cmd[0])).name} failed") from e


def _process(pack, target, c, expect, hashes, require_dog=True):
    """Run one candidate through every check and write the photo + json. Raises Skip with the reason."""
    if not c["landing"].startswith("https://"):
        raise Skip("no https landing page")
    if c["landing"] in used_urls() or c["landing"] in rejected():
        raise Skip("source already used or rejected")
    if c["provider"] == "unsplash":  # confirm the photo page still says it is free (not Unsplash+)
        page = http(c["landing"], wait=True, limit=3_000_000).decode("utf-8", "replace")
        if "Free to use under the" not in page or "Unsplash License" not in page:
            raise Skip("unsplash page does not confirm the free licence")
    tmp = Path(tempfile.mkdtemp(prefix="img-"))
    try:
        data = http(c["download"], wait=True)
        kind = sniff(data)
        if not kind:
            raise Skip("not an image")
        src = tmp / f"dl.{kind}"
        src.write_bytes(data)
        norm = tmp / "norm.png"  # autorotated, at most 1600 px, so Vision boxes match the crop
        r = subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(src), "-frames:v", "1", "-vf",
                            "scale='min(1600,iw)':'min(1600,ih)':force_original_aspect_ratio=decrease", str(norm)], capture_output=True)
        if r.returncode != 0 or not norm.is_file():
            raise Skip("ffmpeg decode failed")
        v = vision(norm)
        why = vision_verdict(v, expect, require_dog)
        if why:
            raise Skip(why)
        box = max((a["box"] for a in v["animals"] if a["label"] == "Dog" and a["conf"] >= 0.5), key=lambda b: b[2] * b[3], default=None)
        x, y, side = square_crop(v["width"], v["height"], box)
        sq = tmp / "sq.png"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(norm), "-vf", f"crop={side}:{side}:{x}:{y},scale={SIDE}:{SIDE}:flags=lanczos",
                        str(sq)], check=True, capture_output=True)
        out = tmp / "out.webp"
        cwebp(sq, out)
        h = dhash_file(out)
        dest = image_path(pack, target)
        for p, oh in hashes.items():
            if p != dest and ham(h, oh) <= DHASH_NEAR:
                raise Skip(f"near-duplicate of {p.name}")
        generic = {"openverse", "wikimedia commons"}
        mine = {o["image_credit"]["author"].lower() for pk, tg, _, o in all_photos() if pk == pack and tg != target}
        if c["author"].lower() in mine - generic:
            raise Skip("author already has a photo in this pack")
        if c["tier3_needs_author"] and not c["author"]:
            raise Skip("CC-BY without author")
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(out, dest)
        hashes[dest] = h
        credit = {"title": c["title"][:120] or f"Photo by {c['author']}", "author": c["author"], "license": c["license"],
                  "source_url": c["landing"]}
        d = load_pack(pack)
        set_image(d, target, image_rel(pack, target), credit)
        save_pack(pack, d)
        return credit
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def prep(c):
    c["tier3_needs_author"] = tier_of(c["license"]) == 3
    return c


def terms_for(pack, target):
    """(terms, expect, require_dog) from tools/image_terms/<pack>.json."""
    f = TOOLS / "image_terms" / f"{pack}.json"
    if not f.is_file():
        sys.exit(f"no tools/image_terms/{pack}.json")
    t = json.loads(f.read_text(encoding="utf-8"))
    first = t["cover_terms"] if target == "cover" else t["sounds"].get(target, [])
    return first + t["terms"], t["expect"], t.get("require_dog", True)


def cmd_auto(pack, only, max_tries=60):
    d = load_pack(pack)
    targets = [t for t in (["cover"] + [s["id"] for s in d["sounds"]])
               if (not only or t in only) and not target_obj(d, t).get("image")]
    hashes = existing_hashes()
    needs = []
    for t in targets:
        terms, expect, require_dog = terms_for(pack, t)
        done, tries = False, 0
        for tier in (1, 2, 3):
            for term in terms:
                for page in (1, 2):
                    for c in search(term, tier, page):
                        if tries >= max_tries or done:
                            break
                        tries += 1
                        try:
                            cr = process(pack, t, prep(c), expect, hashes, require_dog)
                            print(f"OK   {t:28} {c['key']:34} {cr['license']:9} {cr['author'][:24]} [{term}]")
                            done = True
                        except Skip as e:
                            tries -= isinstance(e, NetSkip)
                            print(f"skip {t:28} {c['key']:34} {e}", file=sys.stderr)
                    if done or tries >= max_tries:
                        break
                if done or tries >= max_tries:
                    break
            if done or tries >= max_tries:
                break
        if not done:
            needs.append(t)
    if needs:
        print("NEEDS ATTENTION: " + ", ".join(needs))
        return 1
    return 0


def cmd_pick(pack, target, key):
    c = recall(key)
    if not c:
        sys.exit(f"{key} is not in the candidate cache: run search first")
    d = load_pack(pack)
    target_obj(d, target)
    _, expect, require_dog = terms_for(pack, target)
    try:
        cr = process(pack, target, prep(c), expect, existing_hashes(image_path(pack, target)), require_dog)
    except Skip as e:
        sys.exit(f"REJECT {e}")
    print(f"OK {target} {cr['license']} {cr['author']}")


def cmd_drop(pack, target):
    d = load_pack(pack)
    obj = target_obj(d, target)
    if obj.get("image"):
        url = obj["image_credit"]["source_url"]
        (TOOLS / "rejected").mkdir(exist_ok=True)
        with (TOOLS / "rejected" / f"{pack}.txt").open("a", encoding="utf-8") as f:
            f.write(url + "\n")
    for k in ("image", "image_credit", "image_reuse_of"):
        obj.pop(k, None)
    save_pack(pack, d)
    image_path(pack, target).unlink(missing_ok=True)
    print(f"dropped {target}")


def cmd_reuse(pack, target, frm):
    """Tier 4, last resort: <from> is 'pack/sound id' (or 'pack/cover') in a pack whose order differs by 3+."""
    fpack, fid = frm.split("/", 1)
    src, dst = load_pack(fpack), load_pack(pack)
    if abs(src["order"] - dst["order"]) < 3:
        sys.exit("REJECT packs are fewer than 3 order steps apart")
    so = target_obj(src, fid)
    if not so.get("image"):
        sys.exit("source has no photo")
    first = "cover:" + fpack if fid == "cover" else fid
    image_path(pack, target).parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(image_path(fpack, fid), image_path(pack, target))
    set_image(dst, target, image_rel(pack, target), dict(so["image_credit"]), reuse_of=first)
    save_pack(pack, dst)
    print(f"reused {first} for {pack}/{target}")


def cmd_sheet(pack, out, cell=160, cols=5):
    d = load_pack(pack)
    items = [("cover", "Cover", d)] + [(s["id"], s["titles"]["en"], s) for s in d["sounds"]]
    items = [i for i in items if i[2].get("image")]
    tmp = Path(tempfile.mkdtemp(prefix="sheet-"))
    try:
        for n, (t, title, o) in enumerate(items, 1):
            subprocess.run(["dwebp", "-quiet", str(image_path(pack, t)), "-o", str(tmp / f"{n:02d}.png")], check=True)
            print(f"{n:2} {t:28} {title[:26]:26} {o['image_credit']['license']}")
        rows = -(-len(items) // cols)
        q = 4
        while True:
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-framerate", "1", "-i", str(tmp / "%02d.png"), "-vf",
                            f"scale={cell}:{cell},tile={cols}x{rows}", "-frames:v", "1", "-q:v", str(q), str(out)], check=True)
            if Path(out).stat().st_size < 250_000 or q >= 20 or cell > 200:
                break
            q += 3
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def cmd_search(q, tier):
    for t in ([tier] if tier else [1, 2, 3]):
        for c in search(q, t):
            print(f"T{t} {c['key']:34} {c['license']:9} {c['width']}x{c['height']} {c['author'][:22]:22} {c['title'][:40]} {c['landing']}")


# ---------- selftest ----------

def selftest():
    ok = lambda cond, msg: (print(("ok   " if cond else "FAIL ") + msg), cond)[1]
    res = []
    res.append(ok([lic_openverse("cc0", "1.0"), lic_openverse("pdm", "1.0"), lic_openverse("by", "4.0"), lic_openverse("by", "2.5")]
                  == ["CC0", "PDM", "CC-BY-4.0", "CC-BY-2.5"], "openverse accepts cc0 pdm by"))
    res.append(ok(all(lic_openverse(a, "4.0") is None for a in ("by-sa", "by-nc", "by-nd", "by-nc-sa", "", None)), "openverse rejects sa nc nd unknown"))
    res.append(ok(lic_openverse("by", "1.0") is None, "openverse rejects by 1.0"))
    res.append(ok([lic_commons(s, "") for s in COMMONS_OK] == list(COMMONS_OK.values()), "commons accepts allowlist"))
    res.append(ok(all(lic_commons(s, "") is None for s in ("CC BY-SA 4.0", "CC BY-NC 2.0", "GFDL", "Unknown")), "commons rejects sa nc unknown"))
    res.append(ok(lic_commons("CC0", "trademarked") is None, "commons rejects Restrictions"))
    res.append(ok([sniff(b"\xff\xd8\xff\xe0x"), sniff(b"\x89PNG\r\n\x1a\nx"), sniff(b"RIFF\0\0\0\0WEBPVP8 ")] == ["jpg", "png", "webp"], "sniff image types"))
    res.append(ok(sniff(b"<!DOCTYPE html>") is None and sniff(b"") is None, "sniff rejects html and empty"))
    grid = bytes(range(72))
    inv = bytes(255 - b for b in grid)
    res.append(ok(ham(dhash_bits(grid), dhash_bits(grid)) == 0, "dhash identical is 0"))
    res.append(ok(ham(dhash_bits(grid), dhash_bits(inv)) > DHASH_NEAR, "dhash inverted is far"))
    good = True
    for w, h, box in ((1600, 900, (0.4, 0.3, 0.3, 0.4)), (800, 1200, (0.0, 0.0, 0.2, 0.2)), (1000, 1000, (0.9, 0.9, 0.1, 0.1)), (500, 400, None)):
        x, y, s = square_crop(w, h, box)
        good &= 0 <= x and 0 <= y and x + s <= w and y + s <= h and s >= 1
    x, y, s = square_crop(1600, 900, (0.4, 0.3, 0.2, 0.2))  # box centre (0.5, 0.6 from bottom) -> pixel (800, 540)
    good &= abs((x + s / 2) - 800) <= 1 and abs((y + s / 2) - 540) <= 1
    res.append(ok(good, "crop stays inside the image and centres on the box"))
    items = [
        {"id": "a", "plus": False, "premium": False, "sponsorship": None, "urls": {"raw": "https://images.unsplash.com/photo-1"}},
        {"id": "b", "plus": True, "premium": False, "sponsorship": None, "urls": {"raw": "https://images.unsplash.com/photo-2"}},
        {"id": "c", "plus": False, "premium": True, "sponsorship": None, "urls": {"raw": "https://images.unsplash.com/photo-3"}},
        {"id": "d", "plus": False, "premium": False, "sponsorship": {"sponsor": {}}, "urls": {"raw": "https://images.unsplash.com/photo-4"}},
        {"id": "e", "plus": False, "premium": False, "sponsorship": None, "urls": {"raw": "https://plus.unsplash.com/premium_photo-5"}},
    ]
    res.append(ok([i["id"] for i in items if unsplash_ok(i)] == ["a"], "unsplash drops plus premium sponsored plus-host"))
    L = lambda **kw: [{"id": k, "conf": c} for k, c in kw.items()]
    good_v = {"width": 800, "height": 800, "faces": 0, "text": [], "labels": L(dog=0.9), "animals": []}
    dog_animal = dict(good_v, labels=[], animals=[{"label": "Dog", "conf": 0.8, "box": [0.1, 0.1, 0.5, 0.5]}])
    wolf = dict(good_v, labels=L(coyote_wolf=0.8))
    res.append(ok(vision_verdict(good_v, []) is None and vision_verdict(dog_animal, []) is None, "vision accepts a dog label and an animal Dog"))
    res.append(ok(vision_verdict(wolf, ["coyote_wolf"]) is None and vision_verdict(wolf, []), "coyote_wolf passes only when expected"))
    bad = {"face": dict(good_v, faces=1), "300 px": dict(good_v, width=300), "text": dict(good_v, text=["SALE"]),
           "people": dict(good_v, labels=L(dog=0.9, people=0.4)), "dog + cat": dict(good_v, labels=L(dog=0.9, cat=0.5)),
           "animal Cat": dict(good_v, animals=[{"label": "Cat", "conf": 0.9, "box": [0, 0, 1, 1]}]),
           "wolf over dog": dict(good_v, labels=L(coyote_wolf=0.8, dog=0.4)), "prairie_dog": dict(good_v, labels=L(prairie_dog=0.9)),
           "no dog": dict(good_v, labels=L(sofa=0.9))}
    res.append(ok(all(vision_verdict(b, []) for b in bad.values()), "vision rejects " + ", ".join(bad)))
    obj = dict(good_v, labels=L(doorbell=0.9))
    res.append(ok(vision_verdict(obj, [], require_dog=False) is None and vision_verdict(obj, [])
                  and vision_verdict(dict(good_v, labels=L(cat=0.9)), [], require_dog=False),
                  "require_dog=False allows an object photo but still rejects a cat"))
    rt = Path(tempfile.mkdtemp(prefix="selftest-"))
    try:
        (rt / "rejected").mkdir()
        (rt / "rejected" / "a.txt").write_text("https://x/1\n")
        (rt / "rejected" / "b.txt").write_text("https://x/2\n\n")
        res.append(ok(rejected(rt) == {"https://x/1", "https://x/2"}, "rejected() unions the per-pack files"))
    finally:
        shutil.rmtree(rt, ignore_errors=True)
    h = _HttpsRedirect()
    r0 = urllib.request.Request("https://api.example/x", headers={"Authorization": "k"})
    same = h.redirect_request(r0, None, 302, "Found", {}, "https://api.example/y")
    other = h.redirect_request(r0, None, 302, "Found", {}, "https://cdn.example/y")
    try:
        h.redirect_request(r0, None, 302, "Found", {}, "http://api.example/y")
        plain = False
    except Skip:
        plain = True
    res.append(ok(plain and same.has_header("Authorization") and not other.has_header("Authorization"),
                  "redirects must be https; Authorization is dropped on another host"))
    skipped = 0
    for out in ("", "\n", "not json", '{"path": "x", "error": "unreadable"}'):
        try:
            parse_vision(out)
        except Skip:
            skipped += 1
    res.append(ok(skipped == 4 and parse_vision(json.dumps(good_v) + "\n") == good_v, "vision output: empty, garbage and unreadable skip the candidate"))
    # the Pexels key must never reach a file
    dummy = "selftest-dummy-" + "key-0123456789"
    old = os.environ.get("PEXELS_API_KEY")
    os.environ["PEXELS_API_KEY"] = dummy
    tmp = Path(tempfile.mkdtemp(prefix="selftest-"))
    try:
        d = {"id": "x", "order": 1, "sounds": [{"id": "x-a"}]}
        set_image(d, "x-a", "images/x/x-a.webp", {"title": "t", "author": "a", "license": "Pexels", "source_url": "https://www.pexels.com/photo/1/"})
        set_image(d, "cover", "images/covers/x.webp", {"title": "t", "author": "a", "license": "Pexels", "source_url": "https://www.pexels.com/photo/2/"})
        (tmp / "x.json").write_text(json.dumps(d, indent=2))
        leaked = any(dummy in p.read_text(errors="ignore") for p in list(tmp.iterdir()) + [Path(__file__)] + list((TOOLS / "image_terms").glob("*.json")))
        res.append(ok(not leaked and list(d)[-1] == "sounds", "pexels key never written; cover keeps sounds last"))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        if old is None:
            os.environ.pop("PEXELS_API_KEY", None)
        else:
            os.environ["PEXELS_API_KEY"] = old
    if all(res):
        print("selftest ok")
    sys.exit(0 if all(res) else 1)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--selftest", action="store_true")
    sub = p.add_subparsers(dest="cmd")
    s = sub.add_parser("search"); s.add_argument("q"); s.add_argument("--tier", type=int, choices=[1, 2, 3])
    s = sub.add_parser("auto"); s.add_argument("pack"); s.add_argument("--only", default="")
    s = sub.add_parser("pick"); s.add_argument("pack"); s.add_argument("target"); s.add_argument("key")
    s = sub.add_parser("drop"); s.add_argument("pack"); s.add_argument("target")
    s = sub.add_parser("reuse"); s.add_argument("pack"); s.add_argument("target"); s.add_argument("source", help="<pack>/<sound id|cover>")
    s = sub.add_parser("sheet"); s.add_argument("pack"); s.add_argument("--out", required=True); s.add_argument("--cell", type=int, default=160)
    a = p.parse_args()
    if a.selftest:
        selftest()
    if a.cmd == "search":
        cmd_search(a.q, a.tier)
    elif a.cmd == "auto":
        sys.exit(cmd_auto(a.pack, {x for x in a.only.split(",") if x}))
    elif a.cmd == "pick":
        cmd_pick(a.pack, a.target, a.key)
    elif a.cmd == "drop":
        cmd_drop(a.pack, a.target)
    elif a.cmd == "reuse":
        cmd_reuse(a.pack, a.target, a.source)
    elif a.cmd == "sheet":
        cmd_sheet(a.pack, a.out, a.cell)
    else:
        p.print_help()


if __name__ == "__main__":
    main()
