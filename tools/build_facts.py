#!/usr/bin/env python3
"""Validate facts/<locale>.json and facts/sources.json (the Fun Fact tab content).

Usage: python3 -I tools/build_facts.py [--check | --selftest | --format]
"""
import json
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOCALES = ["en-US", "ar-EG", "de-DE", "es-ES", "fil-PH", "fr-FR", "hi-IN", "id-ID", "it-IT", "ja-JP", "ko-KR", "pt-BR", "ru-RU"]
MIN_FACTS = 120
MAX_BYTES = 262144
ID = re.compile(r"^f\d{3}$")


def canon(obj):
    return json.dumps(obj, ensure_ascii=False, indent=2) + "\n"


def limits(loc):
    return (45, 200) if loc == "en-US" else (60, 260)


def check_file(path, errs):
    """Parse one file; returns the object or None. Flags size and non-canonical text."""
    if not path.is_file():
        errs.append(f"{path.name}: missing")
        return None
    raw = path.read_bytes()
    if len(raw) > MAX_BYTES:
        errs.append(f"{path.name}: {len(raw)} bytes, max {MAX_BYTES}")
    try:
        text = raw.decode("utf-8")
        obj = json.loads(text)
    except ValueError as e:
        errs.append(f"{path.name}: bad JSON ({e})")
        return None
    if text != canon(obj):
        errs.append(f"{path.name}: not canonical (run --format)")
    if not isinstance(obj, dict) or obj.get("version") != 1:
        errs.append(f"{path.name}: version must be 1")
        return None
    return obj


def validate(root):
    errs = []
    fdir = root / "facts"
    ids = {}
    for loc in LOCALES:
        obj = check_file(fdir / f"{loc}.json", errs)
        if obj is None:
            continue
        facts = obj.get("facts")
        if not isinstance(facts, list) or not facts:
            errs.append(f"{loc}: facts must be a non-empty list")
            continue
        if len(facts) < MIN_FACTS:
            errs.append(f"{loc}: {len(facts)} facts, need at least {MIN_FACTS}")
        tmax, bmax = limits(loc)
        titles = set()
        loc_ids = []
        for i, f in enumerate(facts):
            fid = f.get("id") if isinstance(f, dict) else None
            loc_ids.append(fid)
            where = f"{loc}/{fid}"
            if not isinstance(fid, str) or not ID.match(fid):
                errs.append(f"{loc}[{i}]: bad id {fid!r}")
            elif fid != f"f{i + 1:03d}":
                errs.append(f"{where}: expected id f{i + 1:03d} (no gaps, no reorder)")
            for key, mx in (("title", tmax), ("body", bmax)):
                v = f.get(key) if isinstance(f, dict) else None
                if not isinstance(v, str) or not v:
                    errs.append(f"{where}: {key} missing or empty")
                    continue
                if v != v.strip():
                    errs.append(f"{where}: {key} has leading/trailing whitespace")
                if "<" in v or "http" in v:
                    errs.append(f"{where}: {key} must not contain '<' or 'http'")
                if len(v) > mx:
                    errs.append(f"{where}: {key} is {len(v)} chars, max {mx}")
            t = f.get("title") if isinstance(f, dict) else None
            if t in titles:
                errs.append(f"{where}: duplicate title")
            titles.add(t)
        ids[loc] = loc_ids
    base = ids.get("en-US")
    for loc, v in ids.items():
        if base is not None and v != base:
            errs.append(f"{loc}: ids/order/count differ from en-US")
    src = check_file(fdir / "sources.json", errs)
    if src is not None:
        s = src.get("sources")
        if not isinstance(s, list):
            errs.append("sources.json: sources must be a list")
        else:
            sids = [x.get("id") if isinstance(x, dict) else None for x in s]
            if base is not None and sids != base:
                errs.append("sources.json: ids must match the facts, in order, one each")
            for x in s:
                if not isinstance(x, dict):
                    continue
                if not str(x.get("url", "")).startswith("https://"):
                    errs.append(f"sources.json/{x.get('id')}: url must start with https://")
                if not isinstance(x.get("note"), str) or not x["note"].strip():
                    errs.append(f"sources.json/{x.get('id')}: note missing or empty")
    return errs


def fmt(root):
    for loc in LOCALES + ["sources"]:
        p = root / "facts" / f"{loc}.json"
        if p.is_file():
            p.write_text(canon(json.loads(p.read_text(encoding="utf-8"))), encoding="utf-8", newline="\n")


def selftest():
    def mk(root, n=2, mutate=None):
        (root / "facts").mkdir(parents=True)
        data = {}
        for loc in LOCALES:
            data[loc] = {"version": 1, "facts": [
                {"id": f"f{i + 1:03d}", "title": f"Title {i + 1}", "body": f"Body {i + 1}"} for i in range(n)]}
        data["sources"] = {"version": 1, "sources": [
            {"id": f"f{i + 1:03d}", "url": "https://example.com/x", "note": "n"} for i in range(n)]}
        if mutate:
            mutate(data)
        for k, v in data.items():
            (root / "facts" / f"{k}.json").write_text(canon(v), encoding="utf-8", newline="\n")

    def expect(what, mutate, needle, n=2, after=None):
        with tempfile.TemporaryDirectory() as d:
            r = Path(d)
            mk(r, n, mutate)
            if after:
                after(r)
            errs = validate(r)
            assert any(needle in e for e in errs), f"{what}: expected {needle!r}, got {errs}"

    global MIN_FACTS
    saved = MIN_FACTS
    MIN_FACTS = 1
    with tempfile.TemporaryDirectory() as d:
        mk(Path(d))
        assert validate(Path(d)) == [], validate(Path(d))
    expect("missing locale", None, "de-DE.json: missing", after=lambda r: (r / "facts/de-DE.json").unlink())
    expect("reordered", lambda d: d["fr-FR"]["facts"].reverse(), "expected id")
    expect("count", lambda d: d["fr-FR"]["facts"].pop(), "differ from en-US")
    expect("bad id", lambda d: d["en-US"]["facts"][0].update(id="x1"), "bad id")
    expect("gap", lambda d: d["en-US"]["facts"][1].update(id="f003"), "expected id")
    expect("empty title", lambda d: d["en-US"]["facts"][0].update(title=""), "title missing")
    expect("angle", lambda d: d["en-US"]["facts"][0].update(body="a<b"), "must not contain")
    expect("en title", lambda d: d["en-US"]["facts"][0].update(title="x" * 46), "max 45")
    expect("de title", lambda d: d["de-DE"]["facts"][0].update(title="x" * 61), "max 60")
    expect("ja title", lambda d: d["ja-JP"]["facts"][0].update(title="x" * 61), "max 60")
    expect("dup title", lambda d: d["en-US"]["facts"][1].update(title="Title 1"), "duplicate title")
    expect("missing source", lambda d: d["sources"]["sources"].pop(), "sources.json: ids")
    expect("http source", lambda d: d["sources"]["sources"][0].update(url="http://x.com"), "https://")
    expect("extra source", lambda d: d["sources"]["sources"].append({"id": "f009", "url": "https://x", "note": "n"}), "sources.json: ids")
    expect("non canonical", None, "not canonical",
           after=lambda r: (r / "facts/en-US.json").write_text(json.dumps(json.loads((r / "facts/en-US.json").read_text())), encoding="utf-8"))
    MIN_FACTS = saved
    expect("too few", None, f"need at least {saved}", n=saved - 1)
    MIN_FACTS = saved
    print("selftest ok")
    return 0


if __name__ == "__main__":
    a = sys.argv[1:]
    if a == ["--selftest"]:
        sys.exit(selftest())
    if a == ["--format"]:
        fmt(ROOT)
        sys.exit(0)
    errs = validate(ROOT)
    if errs:
        print("\n".join(errs))
        sys.exit(1)
    print("facts ok")
    sys.exit(0)
