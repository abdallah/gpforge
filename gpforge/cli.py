"""gpforge CLI -- the orchestrator.

Pipeline for `gpforge fetch "<song>"`:
  1. resolve   -> normalize the query (MusicBrainz, cached)
  2. discover  -> gather scored Candidates from all enabled adapters
  3. gate      -> score any existing GP; if good enough, keep it (done)
  4. build     -> else parse best tab -> Guitar Pro (placeholder rhythm)
  5. refine    -> if audio available, fix rhythm against the recording
  6. save      -> write .gp5 + log provenance to the cache

Designed for a personal "bring your own library" setup: point --library at a
folder of your tabs/GP/audio and it routes automatically.
"""
from __future__ import annotations

import argparse
import logging
import os
import sys

from .cache import Cache
from .gpwrite import write_gp5
from .models import Candidate
from .resolve import resolve_song
from .scoring import score_gp_file
from .sources.local_files import LocalFilesAdapter
from .sources.online import (MusicBrainzResolver, OnlineAudioAdapter,
                             OnlineGPAdapter, OnlineTabAdapter)
from .tabparse import parse_tab

log = logging.getLogger("gpforge")

KEEP_THRESHOLD = 60.0


def build_adapters(args):
    adapters = [LocalFilesAdapter(args.library)]
    # online adapters present but disabled unless explicitly turned on
    online = [OnlineGPAdapter(), OnlineTabAdapter(), OnlineAudioAdapter()]
    if args.online:
        for a in online:
            a.enabled = True
    adapters += online
    return adapters


def discover(adapters, song):
    cands = []
    for a in adapters:
        try:
            found = a.search(song)
            cands.extend(found)
            if found:
                log.info("%s -> %d candidate(s)", a.name, len(found))
        except NotImplementedError as e:
            log.info("%s not implemented: %s", a.name, e)
        except Exception as e:
            log.warning("%s failed: %s", a.name, e)
    return cands


def fetch(args):
    cache = Cache(args.db)
    mb = MusicBrainzResolver(enabled=args.online)
    song = resolve_song(args.query, cache=cache, mb=mb)
    print(f"\n[resolve] {song.label}  (source: {song.source}"
          + (f", tempo {song.tempo}" if song.tempo else "") + ")")

    adapters = build_adapters(args)
    cands = discover(adapters, song)
    gp_c = sorted([c for c in cands if c.kind == "gp"],
                  key=lambda c: c.confidence, reverse=True)
    tab_c = sorted([c for c in cands if c.kind == "tab"],
                   key=lambda c: c.confidence, reverse=True)
    audio_c = sorted([c for c in cands if c.kind == "audio"],
                     key=lambda c: c.confidence, reverse=True)
    print(f"[discover] {len(gp_c)} GP, {len(tab_c)} tab, {len(audio_c)} audio candidate(s)")

    os.makedirs(args.out, exist_ok=True)
    safe = "".join(ch if ch.isalnum() or ch in " -_" else "_" for ch in song.label).strip()
    out_path = os.path.join(args.out, f"{safe or 'output'}.gp5")

    # 3. quality gate on existing GP
    for c in gp_c:
        if not c.path:
            continue
        sc = score_gp_file(c.path, song)
        print(f"[gate] {os.path.basename(c.path)}  score={sc.total} -> {sc.verdict}")
        for n in sc.notes:
            print(f"         - {n}")
        if sc.verdict == "keep":
            import shutil
            shutil.copy(c.path, out_path)
            cache.log_run(args.query, "existing_gp", out_path, sc.total, None,
                          {"kept": c.path, "score": sc.breakdown})
            print(f"\n[done] kept existing GP -> {out_path}")
            cache.close()
            return out_path

    # 4. build from tab
    if not tab_c or not tab_c[0].text:
        print("\n[fail] no usable GP and no tab to build from.")
        cache.log_run(args.query, "failed", None, None, None,
                      {"reason": "no gp >= threshold, no tab"})
        cache.close()
        return None

    best_tab = tab_c[0]
    print(f"[build] parsing tab from {best_tab.source_name} "
          f"(conf {best_tab.confidence}) ...")
    piece = parse_tab(best_tab.text, title=song.title, artist=song.artist,
                      tempo=song.tempo or 120)
    print(f"        {piece.provenance['beats']} beats, "
          f"{piece.provenance['blocks']} block(s), tuning {piece.tuning}")

    # 5. refine with audio if available
    if audio_c and audio_c[0].path:
        print(f"[refine] aligning rhythm against {os.path.basename(audio_c[0].path)} ...")
        from .audio.refine import refine_rhythm
        piece = refine_rhythm(piece, audio_c[0].path, use_demucs=args.demucs)
        print(f"         rhythm_confidence now {piece.rhythm_confidence}")
    else:
        print("[refine] no audio candidate; keeping placeholder rhythm "
              "(rhythm_confidence 0.0)")

    # 6. save
    write_gp5(piece, out_path)
    cache.log_run(args.query, "built_from_tab", out_path, None,
                  piece.rhythm_confidence, piece.provenance)
    print(f"\n[done] built GP from tab -> {out_path}")
    cache.close()
    return out_path


def history(args):
    cache = Cache(args.db)
    rows = cache.recent_runs(args.n)
    if not rows:
        print("no runs yet.")
    for r in rows:
        print(f"#{r['id']:<3} {r['outcome']:<15} {r['query']:<30} "
              f"score={r['gp_score']} rhythm={r['rhythm_conf']} -> {r['out_path']}")
    cache.close()
    return True


def main(argv=None):
    p = argparse.ArgumentParser(prog="gpforge",
                                description="Find or build a Guitar Pro file for a song.")
    p.add_argument("--db", default="gpforge.db")
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="cmd", required=True)

    f = sub.add_parser("fetch", help="find or build a GP file for a song")
    f.add_argument("query", help='song name, e.g. "artist - title"')
    f.add_argument("--library", default="library",
                   help="local folder of your tabs/GP/audio")
    f.add_argument("--out", default="output")
    f.add_argument("--online", action="store_true",
                   help="enable network adapters (MusicBrainz + online sources)")
    f.add_argument("--demucs", action="store_true",
                   help="use Demucs guitar separation before refinement")
    f.set_defaults(func=fetch)

    h = sub.add_parser("history", help="show recent runs")
    h.add_argument("-n", type=int, default=10)
    h.set_defaults(func=history)

    args = p.parse_args(argv)
    logging.basicConfig(
        level=logging.INFO if args.verbose else logging.WARNING,
        format="  %(levelname)s %(name)s: %(message)s",
    )
    return args.func(args)


if __name__ == "__main__":
    sys.exit(0 if main() else 1)
