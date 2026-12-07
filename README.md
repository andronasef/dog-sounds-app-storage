# dog-sounds-app-storage

Audio and catalog for the Dog Sounds app, served by GitHub Pages at
https://andronasef.github.io/dog-sounds-app-storage/ (`catalog.json` plus `sounds/<pack>/<slug>.mp3`,
`images/`, `packs/`, `facts/`). All clips are real dog (or toy) recordings under CC0 or CC-BY.
Every clip is listed in `LICENSES.md` with its attribution. Never NC, ND, SA or unlicensed material.

## Tools

Python stdlib only (plus curl, ffmpeg, ffprobe). Run from this directory.

```sh
python3 -I tools/build_catalog.py --check      # validate packs, images, licenses
python3 -I tools/build_catalog.py --selftest   # prints "selftest ok"
python3 -I tools/fetch_images.py --selftest
python3 -I tools/fetch.py selftest
python3 -I tools/fetch.py search "dog bark" --license cc0
```

- `tools/fetch.py` finds, checks, normalizes (`tools/norm.sh`) and adds clips to `packs/<pack>.json`.
- `tools/fetch_images.py` + `tools/vision.swift` find and vet a photo per sound and pack cover.
  `PEXELS_API_KEY` is read from the environment only and never stored.
- `tools/build_facts.py` builds and checks the Fun Fact tab content in `facts/`.
- `tools/image_terms/<pack>.json` holds the photo search terms per pack; `tools/rejected/<pack>.txt` lists dropped photo
  sources per pack (created on the first `drop`); `tools/removed_ids.txt` lists retired sound ids.

## Not published yet

`catalog.json`, `packs/`, `sounds/`, `images/` and `facts/` arrive in Phases 4 and 6 of the Dog Sounds rebrand.
Do not publish an empty or partial `catalog.json`: the app would replace its bundled catalog with it on devices.

## Sourcing workflow

Use `/opt/homebrew/bin/python3 -I` (stdlib Python, isolated mode). Agents cannot listen: add a clip only when its own
page clearly says it is a real dog (or the right toy or trigger) and the license is read on that page.

1. Audio: `fetch.py search "<query>" [--license cc0|by]`, then `fetch.py inspect <freesound url>`, then
   `fetch.py add <pack> <slug> <url> --en "<Title>" [--mood ...] [--cut <start>,<dur>]`.
   Non-Freesound hosts use `add-direct` with `--audio-url --source-url --license --author`.
   Gates: the title/tags (for `add-direct`: `--en` and the slug) must name a dog (wolves only in `bigdogs`, toys in
   `toys`, triggers such as a doorbell in `attention`, where dog sounds and speech are denied); cat, imitation,
   people and other-animal words are denied; 0.3-10 s (30 s for `everyday` and `howls`); max volume in (-30, -0.5] dB.
   Impulsive clips that fail the max-volume gate: rerun with `NORM_LIMIT=0.6` or `0.7`.
2. Titles: `add` writes the English title to every locale; fill the 12 other locales
   (en-US copies en; ar-EG, de-DE, es-ES, fil-PH, fr-FR, hi-IN, id-ID, pt-BR, ru-RU, ja-JP, ko-KR, it-IT) in `packs/<pack>.json`.
3. Photos: write `tools/image_terms/<pack>.json` (`terms`, `expect`, `cover_terms`, `sounds`; `require_dog: false`
   only for `attention`), run `fetch_images.py auto <pack>`, then `sheet <pack> --out <file>` and look at it.
   Bad photo: `drop <pack> <target>` (adds it to `tools/rejected/<pack>.txt`) and `auto <pack> --only <target>`,
   or `pick <pack> <target> <key>` from `search` results.
4. `fetch.py selftest`, `fetch_images.py --selftest` and `build_catalog.py --check` before every commit.
