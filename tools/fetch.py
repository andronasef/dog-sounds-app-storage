#!/usr/bin/env python3
"""Dog sound sourcing tool: list / search / inspect / add / add-direct / selftest (stdlib only).

Run as: python3 -I tools/fetch.py <subcommand> ...
Downloads go to a fresh mkdtemp dir outside the repo and are only handled by ffprobe/ffmpeg.
"""
import argparse
import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import quote_plus, urlparse

ROOT = Path(__file__).resolve().parent.parent
TOOLS = ROOT / "tools"
LOCALES = ["en", "en-US", "ar-EG", "de-DE", "es-ES", "fil-PH", "fr-FR", "hi-IN", "id-ID", "pt-BR", "ru-RU", "ja-JP", "ko-KR", "it-IT"]
SLUG = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
LICENSES = {"CC0", "CC-BY-3.0", "CC-BY-4.0"}
DIRECT_HOSTS = {"bigsoundbank.com", "opengameart.org", "archive.org", "commons.wikimedia.org"}

DOG_SOUND_WORDS = set("bark barks barking barked woof woofs yap yapping yip yips arf".split())
# howl, growl, whine, snore and pant are not here: wolves, people and other animals make them too
DOG_WORDS = set("dog dogs doggy doggie doggo puppy puppies pup pups canine canines hound hounds mutt pooch "
                "husky huskies beagle beagles chihuahua shepherd pug pugs dachshund labrador retriever poodle corgi "
                "terrier bulldog mastiff rottweiler collie spaniel malamute greyhound basset pomeranian schnauzer "
                "dalmatian doberman shiba akita samoyed pitbull bloodhound sheepdog weimaraner".split()) | DOG_SOUND_WORDS
WOLF_WORDS = set("wolf wolves coyote coyotes".split())
TOY_WORDS = set("squeak squeaky squeaker squeaking toy toys ball tennis rope tug chew chewing rubber plush frisbee bone".split())
ATTENTION_WORDS = set("doorbell doorbells bell chime ding dong knock knocks knocking door treat treats bag rustle rustling "
                      "crinkle crinkling wrapper kibble bowl food squeak squeaky squeaker ball whistle whistles whistling".split())
VOCAB = {"bigdogs": DOG_WORDS | WOLF_WORDS, "toys": TOY_WORDS, "attention": ATTENTION_WORDS}
PEOPLE_WORDS = set("man woman people person".split())
SPEECH_WORDS = set("speech talking voice singing music song".split())
DENY = set("human imitation impression impersonation ai synth synthesized generated tts robot "
           "cat cats kitten kittens kitty meow miaow purr purring feline "
           "imitating imitate imitates mimic mimicking fake "
           "fox seal sealion deer parrot".split()) | PEOPLE_WORDS
LONG_PACKS = {"everyday", "howls"}
DEFAULT_MOOD = {"barks": "happy", "puppies": "happy", "howls": "shock", "growls": "angry", "whines": "calm",
                "happy": "happy", "toys": "happy", "bigdogs": "angry", "funny": "shock", "breeds": "calm",
                "everyday": "sleepy", "seasonal": "shock", "attention": "shock"}
MOODS = {"calm", "happy", "sleepy", "angry", "shock"}


def curl(url, out=None, page=False):
    if page:
        time.sleep(2)  # be polite between page fetches
    cmd = ["curl", "-sL", "--fail", "--max-filesize", "20000000", "-A", "curl/8.7.1", url]
    if out:
        cmd += ["-o", str(out)]
    r = subprocess.run(cmd, capture_output=True)
    if r.returncode != 0:
        raise RuntimeError(f"curl failed ({r.returncode}) for {url}")
    return r.stdout.decode("utf-8", "replace") if not out else None


def words(text):
    return set(re.findall(r"[a-z0-9]+", text.lower()))


def license_of(page_html):
    if "creativecommons.org/publicdomain/zero/1.0/" in page_html:
        return "CC0"
    if "creativecommons.org/licenses/by/4.0/" in page_html:
        return "CC-BY-4.0"
    if "creativecommons.org/licenses/by/3.0/" in page_html:
        return "CC-BY-3.0"
    return "UNSUPPORTED"


def parse_sound_page(url):
    h = curl(url, page=True)

    def meta(prop):
        m = re.search(rf'<meta property="{re.escape(prop)}" content="([^"]*)"', h)
        return html.unescape(m.group(1)) if m else ""

    audio = meta("og:audio")
    audio = audio[audio.rfind("https://"):]  # og:audio comes prefixed with the site origin
    m = re.search(r"/people/([^/]+)/sounds/(\d+)/", url)
    canon = f"https://freesound.org/people/{m.group(1)}/sounds/{m.group(2)}/" if m else url
    dm = re.search(r'name="twitter:description" content="([^"]*)"', h)
    dur = re.search(r'duration="([0-9.]+)"', h)
    return {
        "title": meta("og:audio:title"), "author": meta("og:audio:artist"), "license": license_of(h),
        "tags": sorted(set(re.findall(r'href="/browse/tags/([^/"]+)/"', h))),
        "duration": float(dur.group(1)) if dur else 0.0,
        "hq": audio.replace("-lq.mp3", "-hq.mp3"), "url": canon,
        "description": html.unescape(dm.group(1)).strip() if dm else "",
    }


def cmd_list(url):
    seen = set()
    h = curl(url, page=True)
    for m in re.finditer(r'href="/people/([^"/]+)/sounds/(\d+)/"(?:[^>]*?title="([^"]*)")?', h):
        user, sid, title = m.group(1), m.group(2), html.unescape(m.group(3) or "")
        if sid in seen:
            continue
        seen.add(sid)
        print(f"{sid}\t{user}\t{title}")


def cmd_search(q, lic, page):
    f = "Creative+Commons+0" if lic == "cc0" else "Attribution"
    url = f"https://freesound.org/search/?q={quote_plus(q)}&f=license%3A%22{f}%22"
    if page > 1:
        url += f"&page={page}"
    cmd_list(url)


def cmd_inspect(url):
    d = parse_sound_page(url)
    print(f"title: {d['title']}\nauthor: {d['author']}\nlicense: {d['license']}\ntags: {', '.join(d['tags'])}")
    print(f"duration: {d['duration']}\nhq: {d['hq']}\nurl: {d['url']}\ndescription: {d['description']}")


class Reject(Exception):
    pass


def probe_ms(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                       capture_output=True, text=True)
    try:
        return int(round(float(r.stdout.strip()) * 1000))
    except ValueError:
        raise Reject("ffprobe could not read the output")


def max_volume(path):
    r = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-af", "volumedetect", "-f", "null", "-"],
                       capture_output=True, text=True)
    m = re.search(r"max_volume: (-?[0-9.]+) dB", r.stderr)
    if not m:
        raise Reject("volumedetect found no max_volume")
    return float(m.group(1))


def write_json(path, data):
    """Write via a tmp file + os.replace so a parallel reader never sees half a file."""
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def load_pack(pack):
    f = ROOT / "packs" / f"{pack}.json"
    if not f.is_file():
        raise Reject(f"no pack header packs/{pack}.json")
    return f, json.loads(f.read_text(encoding="utf-8"))


def all_source_urls():
    out = set()
    for f in (ROOT / "packs").glob("*.json"):
        for s in json.loads(f.read_text(encoding="utf-8")).get("sounds", []):
            out.add(s["source_url"])
    return out


def pre_gates(pack, slug, source_url, lic):
    f, data = load_pack(pack)
    if not SLUG.fullmatch(slug):
        raise Reject(f"bad slug {slug!r}")
    if any(s["id"] == f"{pack}-{slug}" for s in data["sounds"]):
        raise Reject(f"id {pack}-{slug} already exists")
    if source_url in all_source_urls():
        raise Reject("source_url already used")
    if lic not in LICENSES:
        raise Reject(f"unsupported license {lic}")
    return f, data


def deny_words(pack):
    if pack == "attention":  # a person may ring or knock, but the clip is the clean trigger: no talk, no dog
        return (DENY - PEOPLE_WORDS) | SPEECH_WORDS | DOG_SOUND_WORDS | WOLF_WORDS
    return DENY if pack == "bigdogs" else DENY | WOLF_WORDS  # wolves only in Big Dogs & Wolves


def vocab_gate(pack, text_words):
    vocab = VOCAB.get(pack, DOG_WORDS)
    if not (text_words & vocab):
        raise Reject(f"no {pack} vocabulary word in title/tags")
    bad = text_words & deny_words(pack)
    if bad:
        raise Reject(f"deny word(s): {', '.join(sorted(bad))}")


def process(pack, slug, audio_url, cut, tmp):
    src = tmp / "dl"
    curl(audio_url, out=src)
    if cut:
        start, dur = cut.split(",")
        cutf = tmp / "cut.wav"
        r = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-ss", start, "-t", dur, "-i", str(src),
                            "-c:a", "pcm_s16le", str(cutf)], capture_output=True, text=True)
        if r.returncode != 0:
            raise Reject("ffmpeg cut failed")
        src = cutf
    out = tmp / "out.mp3"
    r = subprocess.run(["bash", str(TOOLS / "norm.sh"), str(src), str(out)], capture_output=True, text=True)
    if r.returncode != 0 or not out.is_file():
        raise Reject("norm.sh failed: " + r.stderr.strip()[-200:])
    ms = probe_ms(out)
    top = 30000 if pack in LONG_PACKS else 10000
    if ms < 300 or ms > top:
        raise Reject(f"duration {ms} ms outside 300-{top}")
    mv = max_volume(out)
    if not (-30 < mv <= -0.5):
        raise Reject(f"max_volume {mv} dB outside (-30, -0.5]")
    return out, ms


def finish(pack, slug, f, data, out, ms, en, fur, mood, lic, author, url):
    dest = ROOT / "sounds" / pack / f"{slug}.mp3"
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(out), str(dest))
    data = json.loads(f.read_text(encoding="utf-8"))  # re-read: a photo run may have saved this pack meanwhile
    n = len(data["sounds"])
    data["sounds"].append({
        "id": f"{pack}-{slug}", "file": f"sounds/{pack}/{slug}.mp3", "duration_ms": ms,
        "titles": {k: en for k in LOCALES},  # placeholder: edit the 12 other locales in the pack JSON
        "face": {"fur": fur if fur is not None else n % 6, "mood": mood or DEFAULT_MOOD[pack]},
        "license": lic, "author": author, "source_url": url,
    })
    write_json(f, data)
    print(f"OK {pack}-{slug} {ms}ms {lic} {author}")


def run_add(a):
    tmp = Path(tempfile.mkdtemp())
    try:
        if a.cmd == "add":
            d = parse_sound_page(a.url)
            f, data = pre_gates(a.pack, a.slug, d["url"], d["license"])
            vocab_gate(a.pack, words(d["title"]) | set(w for t in d["tags"] for w in words(t)))
            audio_url, lic, author, url = d["hq"], d["license"], d["author"], d["url"]
        else:
            host = (urlparse(a.source_url).hostname or "").removeprefix("www.")
            if host not in DIRECT_HOSTS:
                raise Reject(f"source host {host} not allowed")
            f, data = pre_gates(a.pack, a.slug, a.source_url, a.license)
            if not a.author.strip():
                raise Reject("author is required")
            vocab_gate(a.pack, words(a.en) | words(a.slug.replace("-", " ")))
            audio_url, lic, author, url = a.audio_url, a.license, a.author, a.source_url
        if a.mood and a.mood not in MOODS:
            raise Reject(f"bad mood {a.mood}")
        out, ms = process(a.pack, a.slug, audio_url, a.cut, tmp)
        finish(a.pack, a.slug, f, data, out, ms, a.en, a.fur, a.mood, lic, author, url)
    except Reject as e:
        print(f"REJECT {e}")
        sys.exit(2)
    except RuntimeError as e:
        print(f"REJECT {e}")
        sys.exit(2)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def selftest():
    res = []

    def ok(cond, msg):
        print(("ok   " if cond else "FAIL ") + msg)
        res.append(cond)

    def gate(pack, text):
        try:
            vocab_gate(pack, words(text))
            return True
        except Reject:
            return False

    for pack, text in (("barks", "dog barking"), ("barks", "classic bark"), ("bigdogs", "wolf howl"), ("toys", "squeaky toy"),
                       ("breeds", "husky howling"), ("everyday", "dog drinking water"), ("attention", "doorbell ding dong"),
                       ("attention", "man knocking on door"), ("attention", "treat bag rustle")):
        ok(gate(pack, text), f"vocab passes {pack}: {text}")
    for pack, text in (("barks", "cat meow"), ("barks", "dog and cat"), ("barks", "husky wolf howl"), ("howls", "howling"),
                       ("barks", "parrot dog bark imitation"), ("barks", "fox barking"), ("everyday", "man snoring"),
                       ("barks", "doorbell"), ("attention", "dog barking at doorbell"), ("attention", "woman talking at door")):
        ok(not gate(pack, text), f"vocab rejects {pack}: {text}")
    packs = set("barks puppies howls growls whines happy toys bigdogs funny breeds everyday seasonal attention".split())
    ok(set(DEFAULT_MOOD) == packs and set(DEFAULT_MOOD.values()) <= MOODS, "DEFAULT_MOOD covers the 13 dog packs")
    ok(LONG_PACKS == {"everyday", "howls"}, "long packs are everyday and howls")
    ok(len(LOCALES) == 14 and LOCALES[-3:] == ["ja-JP", "ko-KR", "it-IT"], "14 title locales")
    tmp = Path(tempfile.mkdtemp(prefix="selftest-"))
    try:
        d = {"id": "x", "titles": {"ja-JP": "吠え声"}, "sounds": []}
        write_json(tmp / "x.json", d)
        ok(json.loads((tmp / "x.json").read_text(encoding="utf-8")) == d and not list(tmp.glob("*.tmp")),
           "write_json round-trips and leaves no .tmp")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    if all(res):
        print("selftest ok")
    sys.exit(0 if all(res) else 1)


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("list"); s.add_argument("url")
    s = sub.add_parser("search"); s.add_argument("q"); s.add_argument("--license", choices=["cc0", "by"], default="cc0"); s.add_argument("--page", type=int, default=1)
    s = sub.add_parser("inspect"); s.add_argument("url")
    sub.add_parser("selftest")
    for name in ("add", "add-direct"):
        s = sub.add_parser(name)
        s.add_argument("pack"); s.add_argument("slug")
        if name == "add":
            s.add_argument("url")
        else:
            s.add_argument("--audio-url", required=True); s.add_argument("--source-url", required=True)
            s.add_argument("--license", required=True); s.add_argument("--author", required=True)
        s.add_argument("--en", required=True); s.add_argument("--fur", type=int); s.add_argument("--mood"); s.add_argument("--cut")
    a = p.parse_args()
    try:
        if a.cmd == "list":
            cmd_list(a.url)
        elif a.cmd == "search":
            cmd_search(a.q, a.license, a.page)
        elif a.cmd == "inspect":
            cmd_inspect(a.url)
        elif a.cmd == "selftest":
            selftest()
        else:
            run_add(a)
    except RuntimeError as e:
        print(f"ERROR {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
