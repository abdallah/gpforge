# gpforge

A personal-use tool that takes a song name and either **finds a good Guitar Pro
file** for it or **builds one from a tab**, optionally **refining the rhythm
against a recording**.

> Scope: this is built for a personal "bring your own library" setup. The online
> source adapters are present but **disabled by default** — you decide what
> sources to enable and implement, and each carries its own terms-of-service
> considerations. The local-files path and audio refinement work fully offline.

## The pipeline

```
fetch "artist - title"
   │
   ├─ 1. resolve   normalize via MusicBrainz (open API), cached; raw fallback offline
   ├─ 2. discover  every enabled adapter returns scored Candidates (gp / tab / audio)
   ├─ 3. gate      score any existing GP; if score ≥ 60 → keep it, done
   ├─ 4. build     else parse the best tab → Guitar Pro (placeholder rhythm)
   ├─ 5. refine    if audio is present → rewrite durations from the recording
   └─ 6. save      write .gp5 + log provenance to a local SQLite cache
```

The key design idea from the planning discussion: the tab is a **strong prior**,
so using audio to fix rhythm is *alignment*, not blind transcription — far more
tractable. The tab gives pitches/positions; the audio gives timing.

## Install

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e .            # core: tab → GP, quality gate, local sources
pip install -e ".[audio]"   # adds librosa/soundfile for rhythm refinement
pip install -e ".[ai]"      # adds anthropic SDK for --ai vision parsing
```

For screenshot OCR (non-AI path), install `tesseract` separately. On macOS/Homebrew:

```bash
brew install tesseract
```

On macOS with Homebrew Python, `pip` may refuse to install into the system
environment (`externally-managed-environment`, per PEP 668). Use a virtualenv
as shown above, or activate your existing one before running the `pip install`
commands.

## Use

```bash
# build from a tab in your library (placeholder rhythm)
gpforge fetch "Practice Riff" --library ./library

# if a matching audio file is in the library, rhythm gets refined automatically
gpforge fetch "Audio Demo" --library ./library

# keep an existing GP if it passes the quality gate
gpforge fetch "Some Song" --library ./library

# enable MusicBrainz resolution, online search/import, and preview-audio lookup
gpforge fetch "artist - title" --online --search-limit 5

# discovery-only web search: return GP/tab links for review, don't fetch them
gpforge search "artist - title" --online --kind all

# search and download the first result into your library
gpforge search "artist - title" --online --kind gp --download-first --library ./library

# dedicated download mode: search, show matches, then import result 1 into the library
gpforge download "artist - title" --online --kind all --result-index 1 --library ./library

# direct download mode: import a known GP/tab URL into the library without searching
gpforge download "https://example.com/path/to/file-or-download-url" --library ./library

# screenshot mode: OCR path (ASCII tab) or geometric fallback (rendered tab)
gpforge image ./shots/tab-1.png ./shots/tab-2.png \
  --title "Song" --artist "Artist" --ocr-out ./output/tab.txt

# screenshot mode: AI vision path — send images to Claude, get structured notes back
# requires ANTHROPIC_API_KEY and: pip install -e ".[ai]"
gpforge image ./shots/tab-1.png ./shots/tab-2.png \
  --title "Song" --artist "Artist" --ai

# debug overlay: write annotated PNGs + JSON dumps for the geometric parser
gpforge image ./shots/tab-1.png --title "Song" --debug-dir ./output/debug

# print review-only links automatically if fetch fails to find a usable GP/tab
gpforge fetch "artist - title" --online --search-web

# optional guitar separation before refinement (needs demucs/torch)
gpforge fetch "Audio Demo" --demucs

gpforge history            # recent runs and outcomes
```

Your library is just a folder. Filenames are fuzzy-matched to the query:
- Guitar Pro: `.gp3 .gp4 .gp5 .gpx .gp`
- tabs: `.txt .tab`
- audio: `.mp3 .wav .m4a .flac .ogg .mp4`

## The quality gate

A found GP is scored 0–100 on: parses cleanly (20), has a guitar track (15),
note content (20), **rhythm variety (25)** — the big tell for auto-generated
all-quarter-note junk — tempo sanity (10), and length vs. the known recording
(10). ≥ 60 is kept; below that it falls through to building from a tab. (Note: a
freshly built placeholder-rhythm file scores ~56 and is *correctly* rejected by
its own gate until refined — that's the intended behavior.)

## What's real vs. stubbed

- **Fully working, offline:** tab parser, GP writer (.gp5), quality gate, local
  library adapter, SQLite cache, audio rhythm refinement (with `[audio]`), and
  screenshot import: ASCII-tab OCR first (needs `tesseract`), then a geometric
  rendered-tab fallback, or Claude vision via `--ai` (needs `ANTHROPIC_API_KEY`).
  The geometric parser includes per-note confidence scoring, a three-tier gate
  (high/medium/low), and debug overlay export (`--debug-dir`).
- **Network-gated:** MusicBrainz resolver with alternative suggestions, online
  GP search/import, tab search/import, and an iTunes preview-audio adapter for
  rhythm refinement when a preview clip is available.
- **Working online path:** `fetch --online` resolves the song name, searches for
  Guitar Pro files first, rejects unusable downloads, then falls back to plain
  text tabs and builds a `.gp5` when it finds a usable source.
- **Search and download commands:** `gpforge search` prints candidate links, and
  `gpforge download` or `gpforge search --download-first` imports the first
  usable GP/tab result into your library.

## Known limitations (honest list)

- ASCII tabs don't encode rhythm; without audio, durations are placeholders.
- Screenshot import works best on clean tab screenshots. It can handle both
  ASCII tab text and rendered six-line tab graphics, but it is still not a full
  sheet-music or generic video-frame transcription system.
- `--online` depends on public search results and page formats outside the repo.
  Right now the reliable path is: direct GP file, GP page with a real download
  link, or a tab page that exposes plain text or a direct `.txt` asset.
- `gpforge search` is still useful as a review step because some sites return
  pages we can inspect but not import automatically.
- Audio refinement v1 maps onsets to beats *in order* and quantizes intervals.
  The marked upgrade is to synthesize the tab to MIDI and DTW-align it — more
  robust to extra/missing onsets and tempo drift.
- Guitar separation (Demucs 6-stem) is an opt-in hook; quality on full mixes
  varies.
- The tab parser handles frets, dead notes, and records technique glyphs;
  mapping bends/slides/hammers to GP note effects is a future pass.

## Layout

```
gpforge/
  cli.py            orchestrator (fetch / image / history / search / download)
  resolve.py        query → ResolvedSong
  models.py         dataclasses (Piece, BeatEv, NoteEv, Candidate, ...)
  ocr.py            screenshot OCR → ASCII tab text
  rendered_tab.py   geometric rendered-tab parser → Piece (+ confidence scoring + debug overlays)
  vision.py         Claude vision parser → Piece (--ai flag)
  tabparse.py       ASCII tab → Piece
  gpwrite.py        Piece → .gp5  (verified PyGuitarPro recipe)
  scoring.py        GP quality gate
  cache.py          SQLite cache
  sources/
    base.py         SourceAdapter interface
    local_files.py  offline library adapter
    online.py       MusicBrainz resolver + network-gated adapter stubs
  audio/
    refine.py       Mode-1 rhythm refinement (librosa; optional)
library/            sample tabs + synthesized demo audio
docs/               feature specs
tests/              unit tests
```
