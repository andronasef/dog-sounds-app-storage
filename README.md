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
python3 -I tools/fetch.py search "dog bark" --license cc0
```

- `tools/fetch.py` finds, checks, normalizes (`tools/norm.sh`) and adds clips to `packs/<pack>.json`.
- `tools/fetch_images.py` + `tools/vision.swift` find and vet a photo per sound and pack cover.
  `PEXELS_API_KEY` is read from the environment only and never stored.
- `tools/build_facts.py` builds and checks the Fun Fact tab content in `facts/`.
- `tools/image_terms.json`, `tools/rejected_images.txt`, `tools/removed_ids.txt` start empty.

## Not published yet

`catalog.json`, `packs/`, `sounds/`, `images/` and `facts/` arrive in Phases 4 and 6 of the Dog Sounds rebrand.
Do not publish an empty or partial `catalog.json`: the app would replace its bundled catalog with it on devices.

## Phase 4 TODO

The tools were copied from the cat storage repo and still carry cat-specific vocabulary:

- `tools/fetch.py`: word lists and mood map keyed by cat pack ids.
- `tools/fetch_images.py`: big-cat set and Vision label checks (cat labels).
- `tools/build_facts.py` and `tools/build_catalog.py`: re-check any cat wording when the dog packs are defined.
