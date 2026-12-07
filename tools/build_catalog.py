#!/usr/bin/env python3
"""Validate packs/*.json and write catalog.json + LICENSES.md.

Usage: python3 -I tools/build_catalog.py [--check | --selftest]
"""
import json
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOCALES = ["en", "en-US", "ar-EG", "de-DE", "es-ES", "fil-PH", "fr-FR", "hi-IN", "id-ID", "pt-BR", "ru-RU", "ja-JP", "ko-KR", "it-IT"]
COLORS = {"butter", "blush", "lilac", "mint", "peach"}
MOODS = {"calm", "happy", "sleepy", "angry", "shock"}
LICENSES = {"CC0", "CC-BY-3.0", "CC-BY-4.0"}
IMAGE_SIDE = (256, 384)
IMAGE_MAX_BYTES = 40960
IMAGE_LICENSES = {"CC0", "PDM", "CC-BY-2.0", "CC-BY-2.5", "CC-BY-3.0", "CC-BY-4.0", "Unsplash", "Pexels"}
SLUG = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
MIN_VISIBLE = 6


def check_titles(t, where, errs):
    if not isinstance(t, dict):
        errs.append(f"{where}: titles is not an object")
        return
    for k in LOCALES:
        if not isinstance(t.get(k), str) or not t[k].strip():
            errs.append(f"{where}: titles.{k} missing or empty")


def webp_size(data):
    """(width, height) of a WebP from its first chunk header, or None."""
    if len(data) < 30 or data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        return None
    kind, p = data[12:16], data[20:]
    if kind == b"VP8 " and p[3:6] == b"\x9d\x01\x2a":
        return int.from_bytes(p[6:8], "little") & 0x3FFF, int.from_bytes(p[8:10], "little") & 0x3FFF
    if kind == b"VP8L" and p[0] == 0x2F:
        v = int.from_bytes(p[1:5], "little")
        return (v & 0x3FFF) + 1, ((v >> 14) & 0x3FFF) + 1
    if kind == b"VP8X":
        return int.from_bytes(p[4:7], "little") + 1, int.from_bytes(p[7:10], "little") + 1
    return None


def check_image_file(path, where, errs):
    data = path.read_bytes()
    if len(data) > IMAGE_MAX_BYTES:
        errs.append(f"{where}: image is {len(data)} bytes, max {IMAGE_MAX_BYTES}")
    size = webp_size(data)
    if size is None:
        errs.append(f"{where}: image is not a WebP")
    elif size[0] != size[1]:
        errs.append(f"{where}: image must be square, is {size[0]}x{size[1]}")
    elif not IMAGE_SIDE[0] <= size[0] <= IMAGE_SIDE[1]:
        errs.append(f"{where}: image side must be {IMAGE_SIDE[0]}-{IMAGE_SIDE[1]} px, is {size[0]}")


def check_image(root, obj, expected, where, errs):
    """Validate the image + image_credit of a sound or pack; a photo is mandatory."""
    img = obj.get("image")
    if img is None:
        errs.append(f"{where}: image missing (every sound and pack needs a photo)")
        return
    if img != expected:
        errs.append(f"{where}: image must be {expected}")
        return
    if not (root / img).is_file():
        errs.append(f"{where}: image {img} does not exist")
    else:
        check_image_file(root / img, where, errs)
    cr = obj.get("image_credit")
    if not isinstance(cr, dict):
        errs.append(f"{where}: image_credit missing")
        return
    for k in ("title", "author", "license", "source_url"):
        if not isinstance(cr.get(k), str) or not cr[k].strip():
            errs.append(f"{where}: image_credit.{k} missing or empty")
    if cr.get("license") not in IMAGE_LICENSES:
        errs.append(f"{where}: bad image license {cr.get('license')!r}")
    if not str(cr.get("source_url", "")).startswith("https://"):
        errs.append(f"{where}: image_credit.source_url must start with https://")


def load_packs(root):
    packs = []
    for f in sorted((root / "packs").glob("*.json")):
        packs.append((f, json.loads(f.read_text(encoding="utf-8"))))
    return packs


def validate(root, packs):
    errs = []
    seen_ids = set()
    for f, p in packs:
        pid = p.get("id")
        if not isinstance(pid, str) or not re.fullmatch(r"[a-z]+", pid):
            errs.append(f"{f.name}: bad pack id {pid!r}")
            continue
        if f.stem != pid:
            errs.append(f"{f.name}: file name does not match pack id {pid}")
        if p.get("color") not in COLORS:
            errs.append(f"{pid}: bad color {p.get('color')!r}")
        if not isinstance(p.get("locked"), bool):
            errs.append(f"{pid}: locked must be a bool")
        if not isinstance(p.get("order"), int) or isinstance(p.get("order"), bool):
            errs.append(f"{pid}: order must be an int")
        if not isinstance(p.get("emoji"), str) or not p.get("emoji"):
            errs.append(f"{pid}: emoji missing")
        check_titles(p.get("titles"), f"{pid}", errs)
        check_image(root, p, f"images/covers/{pid}.webp", pid, errs)
        for s in p.get("sounds", []):
            sid = s.get("id", "?")
            w = f"{pid}/{sid}"
            m = re.fullmatch(rf"{pid}-(.+)", sid) if isinstance(sid, str) else None
            slug = m.group(1) if m else None
            if not slug or not SLUG.fullmatch(slug):
                errs.append(f"{w}: id must be {pid}-<slug> with a lowercase-hyphen slug")
                continue
            if sid in seen_ids:
                errs.append(f"{w}: duplicate id")
            seen_ids.add(sid)
            if s.get("file") != f"sounds/{pid}/{slug}.mp3":
                errs.append(f"{w}: file must be sounds/{pid}/{slug}.mp3")
            elif not (root / s["file"]).is_file():
                errs.append(f"{w}: file {s['file']} does not exist")
            check_titles(s.get("titles"), w, errs)
            check_image(root, s, f"images/{pid}/{sid}.webp", w, errs)
            face = s.get("face") or {}
            fur = face.get("fur")
            if not isinstance(fur, int) or isinstance(fur, bool) or not 0 <= fur <= 5:
                errs.append(f"{w}: face.fur must be 0-5")
            if face.get("mood") not in MOODS:
                errs.append(f"{w}: bad face.mood {face.get('mood')!r}")
            d = s.get("duration_ms")
            if not isinstance(d, int) or isinstance(d, bool) or d <= 0:
                errs.append(f"{w}: duration_ms must be a positive int")
            if s.get("license") not in LICENSES:
                errs.append(f"{w}: bad license {s.get('license')!r}")
            if not str(s.get("source_url", "")).startswith("https://"):
                errs.append(f"{w}: source_url must start with https://")
            if not isinstance(s.get("author"), str) or not s["author"].strip():
                errs.append(f"{w}: author is empty")
    # one source photo may serve two targets only when declared and far apart
    users = {}
    for f, p in packs:
        if isinstance(p.get("order"), int):
            if p.get("image"):
                users.setdefault(p["image_credit"].get("source_url") if isinstance(p.get("image_credit"), dict) else None, []).append(
                    (f"cover:{p.get('id')}", p["order"], p))
            for s in p.get("sounds", []):
                if s.get("image"):
                    users.setdefault(s["image_credit"].get("source_url") if isinstance(s.get("image_credit"), dict) else None, []).append(
                        (s.get("id"), p["order"], s))
    orders = {i: o for group in users.values() for i, o, _ in group}
    for url, group in users.items():
        for tid, order, obj in group[1:]:
            first = group[0][0]
            ref = obj.get("image_reuse_of")
            if ref != first:
                errs.append(f"{tid}: image source {url} already used by {first} (declare image_reuse_of)")
            elif abs(orders[first] - order) < 3:
                errs.append(f"{tid}: reused image of {first} must be 3+ pack positions away")
    # survival rule (Pitfall 8, D-02)
    cat = root / "catalog.json"
    if cat.is_file():
        removed = set()
        rf = root / "tools" / "removed_ids.txt"
        if rf.is_file():
            removed = {l.strip() for l in rf.read_text(encoding="utf-8").splitlines() if l.strip() and not l.startswith("#")}
        old = json.loads(cat.read_text(encoding="utf-8"))
        for op in old.get("packs", []):
            for os_ in op.get("sounds", []):
                if os_["id"] not in seen_ids and os_["id"] not in removed:
                    errs.append(f"{os_['id']}: shipped id vanished (list it in tools/removed_ids.txt to retire it)")
    return errs


def with_image(src, base):
    """Copy the optional image fields of src onto the output dict base."""
    for k in ("image", "image_credit"):
        if k in src:
            base[k] = src[k]
    return base


def build(root, packs):
    out = []
    photos = []
    for _, p in sorted(packs, key=lambda x: x[1]["order"]):
        sounds = p.get("sounds", [])
        out.append(with_image(p, {
            "id": p["id"], "emoji": p["emoji"], "color": p["color"], "locked": p["locked"],
            "hidden": len(sounds) < MIN_VISIBLE, "order": p["order"], "titles": p["titles"],
            "sounds": [with_image(s, {k: s[k] for k in ("id", "file", "duration_ms", "titles", "face", "license", "author", "source_url")})
                       for s in sounds],
        }))
    catalog = json.dumps({"version": 1, "packs": out}, ensure_ascii=False, separators=(",", ":")) + "\n"
    lic = ["# Licenses and credits", "",
           "Every clip is a real recording published under CC0 or a Creative Commons Attribution license.", ""]
    for p in out:
        lic += [f"## {p['titles']['en']} ({p['id']})", ""]
        if not p["sounds"]:
            lic += ["_No clips yet._", ""]
        for s in p["sounds"]:
            lic.append(f"- {s['titles']['en']} - {s['author']} - {s['license']} - {s['source_url']}")
        lic.append("")
        if "image" in p:
            photos.append((f"{p['id']} (cover)", p["image_credit"]))
        photos += [(s["id"], s["image_credit"]) for s in p["sounds"] if "image" in s]
    if photos:
        lic += ["## Photos", "", "Tile and cover photos, with author, license and source.", ""]
        for target, c in photos:
            lic.append(f"- {target} - {c['title']} - {c['author']} - {c['license']} - {c['source_url']}")
        lic.append("")
    return catalog, "\n".join(lic)


def run(root, check_only):
    errs = validate(root, load_packs(root))
    if errs:
        print("\n".join(errs))
        return 1
    if check_only:
        return 0
    catalog, lic = build(root, load_packs(root))
    (root / "catalog.json").write_text(catalog, encoding="utf-8")
    (root / "LICENSES.md").write_text(lic, encoding="utf-8")
    n = sum(len(p.get("sounds", [])) for _, p in load_packs(root))
    print(f"wrote catalog.json ({n} sounds) and LICENSES.md")
    return 0


def selftest():
    def webp(w, h, pad=0):
        v = (w - 1) | ((h - 1) << 14)
        body = b"\x2f" + v.to_bytes(4, "little") + b"\0" * (12 + pad)
        return b"RIFF" + (4 + 8 + len(body)).to_bytes(4, "little") + b"WEBP" + b"VP8L" + len(body).to_bytes(4, "little") + body

    def photo(root, obj, path, source):
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_bytes(webp(320, 320))
        obj["image"] = path
        obj["image_credit"] = {"title": "t", "author": "a", "license": "CC0", "source_url": source}

    def mk(root, sounds_a=6, sounds_b=5, title_missing=False, bad_slug=False, img=None, no_photo=None):
        (root / "packs").mkdir(parents=True)
        (root / "tools").mkdir()
        (root / "tools" / "removed_ids.txt").write_text("# none\n")
        for pid, order, n in (("aaa", 1, sounds_a), ("bbb", 2, sounds_b)):
            (root / "sounds" / pid).mkdir(parents=True)
            titles = {k: "t" for k in LOCALES}
            snds = []
            for i in range(n):
                slug = f"s{i}"
                (root / "sounds" / pid / f"{slug}.mp3").write_bytes(b"x")
                sid = f"{pid}-{'Bad Slug' if bad_slug and pid == 'aaa' and i == 0 else slug}"
                st = dict(titles)
                if title_missing and pid == "aaa" and i == 0:
                    del st["ru-RU"]
                snd = {"id": sid, "file": f"sounds/{pid}/{slug}.mp3", "duration_ms": 500, "titles": st,
                       "face": {"fur": 0, "mood": "calm"}, "license": "CC0", "author": "a",
                       "source_url": "https://example.org/x"}
                if not (no_photo == "sound" and pid == "aaa" and i == 0):
                    photo(root, snd, f"images/{pid}/{sid}.webp", f"https://example.org/{sid}")
                snds.append(snd)
            if img is not None and pid == "aaa":
                (root / "images" / "aaa" / "aaa-s0.webp").write_bytes(img.get("data", webp(320, 320)))
                snds[0]["image"] = img.get("path", "images/aaa/aaa-s0.webp")
                snds[0]["image_credit"] = {"title": "t", "author": "a", "license": img.get("license", "CC0"),
                                           "source_url": img.get("source", "https://example.org/p")}
            pack = {"id": pid, "emoji": "x", "color": "butter", "locked": False, "order": order,
                    "titles": titles, "sounds": snds}
            if not (no_photo == "pack" and pid == "aaa"):
                photo(root, pack, f"images/covers/{pid}.webp", f"https://example.org/{pid}-cover")
            (root / "packs" / f"{pid}.json").write_text(json.dumps(pack))

    def tree(**kw):
        d = Path(tempfile.mkdtemp())
        mk(d, **kw)
        return d

    d = tree()
    assert not validate(d, load_packs(d)), "valid tree must pass"
    cat, _ = build(d, load_packs(d))
    packs = {p["id"]: p for p in json.loads(cat)["packs"]}
    assert packs["bbb"]["hidden"] is True, "5 sounds must be hidden"
    assert packs["aaa"]["hidden"] is False, "6 sounds must be visible"
    d4 = tree(title_missing=True)
    assert validate(d4, load_packs(d4)), "missing title key must fail"
    d2 = tree(bad_slug=True)
    assert validate(d2, load_packs(d2)), "bad slug must fail"
    d3 = tree()
    (d3 / "catalog.json").write_text(cat)
    (d3 / "packs" / "aaa.json").write_text(json.dumps(
        {**json.loads((d3 / "packs" / "aaa.json").read_text()),
         "sounds": json.loads((d3 / "packs" / "aaa.json").read_text())["sounds"][1:]}))
    assert validate(d3, load_packs(d3)), "removed id must fail"
    (d3 / "tools" / "removed_ids.txt").write_text("aaa-s0\n")
    assert not validate(d3, load_packs(d3)), "listed removed id must pass"
    assert not validate(*(lambda t: (t, load_packs(t)))(tree(img={}))), "valid image must pass"
    bad = {
        "wrong path": {"path": "images/aaa/other.webp"},
        "non-WebP": {"data": b"x" * 40},
        "non-square": {"data": webp(320, 256)},
        "400 px": {"data": webp(400, 400)},
        "oversized": {"data": webp(320, 320, IMAGE_MAX_BYTES)},
        "SA licence": {"license": "CC-BY-SA-4.0"},
        "http source": {"source": "http://example.org/p"},
    }
    for name, kw in bad.items():
        t = tree(img=kw)
        assert validate(t, load_packs(t)), f"{name} must fail"
    t = tree(img={})
    (t / "images" / "aaa" / "aaa-s0.webp").unlink()
    assert validate(t, load_packs(t)), "missing image file must fail"
    # same source on two targets: needs image_reuse_of and 3+ positions between packs
    t = tree(img={})
    pb = json.loads((t / "packs" / "bbb.json").read_text())
    pb["sounds"][0].update(image="images/bbb/bbb-s0.webp",
                           image_credit=json.loads((t / "packs" / "aaa.json").read_text())["sounds"][0]["image_credit"])
    pb["order"] = 5
    (t / "packs" / "bbb.json").write_text(json.dumps(pb))
    assert validate(t, load_packs(t)), "undeclared duplicate source must fail"
    pb["sounds"][0]["image_reuse_of"] = "aaa-s0"
    (t / "packs" / "bbb.json").write_text(json.dumps(pb))
    assert not validate(t, load_packs(t)), "declared far-apart reuse must pass"
    pb["order"] = 3
    (t / "packs" / "bbb.json").write_text(json.dumps(pb))
    assert validate(t, load_packs(t)), "reuse of a near pack must fail"
    for what in ("sound", "pack"):
        t = tree(no_photo=what)
        errs = validate(t, load_packs(t))
        assert any("image missing" in e for e in errs), f"{what} without a photo must fail"
    print("selftest ok")
    return 0


if __name__ == "__main__":
    a = sys.argv[1:]
    if a == ["--selftest"]:
        sys.exit(selftest())
    sys.exit(run(ROOT, a == ["--check"]))
