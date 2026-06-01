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
from pathlib import Path
from urllib.parse import urlparse

from .cache import Cache
from .gpwrite import write_gp5
from .models import Candidate, SearchResult
from .ocr import ocr_tab_images
from .rendered_tab import CONFIDENCE_HIGH, CONFIDENCE_LOW, parse_rendered_tab_images
from .vision import parse_tab_images_with_vision
from .resolve import resolve_song
from .scoring import score_gp_file
from .sources.local_files import LocalFilesAdapter
from .sources.online import (MusicBrainzResolver, OnlineAudioAdapter,
                             OnlineGPAdapter, OnlineTabAdapter,
                             WebSearchDiscovery, download_search_result)
from .tabparse import parse_tab

log = logging.getLogger("gpforge")

KEEP_THRESHOLD = 60.0


def _safe_output_stem(label: str) -> str:
    return "".join(ch if ch.isalnum() or ch in " -_" else "_" for ch in label).strip()


def _looks_like_url(value: str) -> bool:
    parsed = urlparse(value)
    return parsed.scheme in {"http", "https", "file"} and bool(parsed.netloc or parsed.path)


def _suggested_name_from_url(url: str) -> str:
    parsed = urlparse(url)
    segments = [segment for segment in parsed.path.split("/") if segment]
    if not segments:
        return "download"
    stem = segments[-1]
    if stem in {"download", "read"} and len(segments) >= 2:
        stem = segments[-2]
    stem = os.path.splitext(stem)[0].strip() or "download"
    return stem.replace("_", " ").replace("-", " ").strip()


def _suggested_name_from_images(image_paths) -> str:
    stem = Path(image_paths[0]).stem.replace("_", " ").replace("-", " ").strip()
    return stem or "image import"


def download_url(url: str, library: str, kind: str = "all"):
    suggested_name = _suggested_name_from_url(url)
    ordered_kinds = ("gp", "tab") if kind == "all" else (kind,)
    for candidate_kind in ordered_kinds:
        downloaded = download_search_result(
            SearchResult(title=suggested_name, url=url, kind=candidate_kind),
            library,
            suggested_name=suggested_name,
        )
        if not downloaded:
            continue
        print(f"[download] saved {downloaded.kind} -> {downloaded.path}")
        return downloaded
    print(f"[download] could not import: {url}")
    return None


def build_adapters(args):
    local = LocalFilesAdapter(args.library)
    online = [
        OnlineGPAdapter(enabled=args.online, index_url=args.online_gp_index),
        OnlineTabAdapter(enabled=args.online, index_url=args.online_tab_index),
        OnlineAudioAdapter(enabled=args.online),
    ]
    adapters = online + [local] if args.online else [local] + online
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


def print_search_results(results):
    if not results:
        return
    print("[search] review these links:")
    for result in results:
        print(f"         - [{result.kind}] {result.title} -> {result.url}")
        if result.snippet:
            print(f"           {result.snippet}")


def print_resolved_song(song):
    print(f"\n[resolve] {song.label}  (source: {song.source})")
    if song.corrected_from:
        print(f"[suggest] corrected query: {song.corrected_from} -> {song.label}")
    if song.alternatives:
        print("[suggest] alternatives: " + " | ".join(song.alternatives[:3]))


def download_result(song, result, library):
    downloaded = download_search_result(result, library, suggested_name=song.label)
    if not downloaded:
        print(f"[download] could not import: {result.url}")
        return None
    print(f"[download] saved {downloaded.kind} -> {downloaded.path}")
    return downloaded


def search_results_for_kind(song, kind, limit):
    searcher = WebSearchDiscovery(enabled=True)
    return searcher.search(song, kinds=(kind,), limit=limit)


def try_import_online(song, library, *, limit=5, preferred_kind="gp"):
    ordered_kinds = [preferred_kind] if preferred_kind in {"gp", "tab"} else []
    for kind in ("gp", "tab"):
        if kind not in ordered_kinds:
            ordered_kinds.append(kind)

    for kind in ordered_kinds:
        results = search_results_for_kind(song, kind, limit)
        if not results:
            continue
        print_search_results(results)
        for result in results:
            downloaded = download_result(song, result, library)
            if downloaded:
                return downloaded, results
    return None, []


def fetch(args):
    cache = Cache(args.db)
    mb = MusicBrainzResolver(enabled=args.online)
    song = resolve_song(args.query, cache=cache, mb=mb)
    print(f"\n[resolve] {song.label}  (source: {song.source}"
          + (f", tempo {song.tempo}" if song.tempo else "") + ")")
    if song.corrected_from:
        print(f"[suggest] corrected query: {song.corrected_from} -> {song.label}")
    if song.alternatives:
        print("[suggest] alternatives: " + " | ".join(song.alternatives[:3]))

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
    safe = _safe_output_stem(song.label)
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

    if args.online and (not tab_c or not tab_c[0].text):
        print("[online] no usable GP; trying tab import ...")
        imported, _ = try_import_online(song, args.library, limit=args.search_limit, preferred_kind="tab")
        if imported and imported.kind == "tab" and imported.text:
            tab_c = [imported] + tab_c

    # 4. build from tab
    if not tab_c or not tab_c[0].text:
        imported = None
        if args.online:
            print("[online] trying web import: GP first, then tab ...")
            imported, _ = try_import_online(song, args.library, limit=args.search_limit, preferred_kind="gp")
            if imported:
                if imported.kind == "gp":
                    gp_c = [imported] + gp_c
                elif imported.kind == "tab" and imported.text:
                    tab_c = [imported] + tab_c

        if not gp_c and (not tab_c or not tab_c[0].text):
            print("\n[fail] no usable GP and no tab to build from.")
            if args.online and args.search_web:
                print_search_results(search_results_for_kind(song, "gp", args.search_limit))
                print_search_results(search_results_for_kind(song, "tab", args.search_limit))
            cache.log_run(args.query, "failed", None, None, None,
                          {"reason": "no gp >= threshold, no tab"})
            cache.close()
            return None

        if gp_c:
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


def search(args):
    mb = MusicBrainzResolver(enabled=args.online)
    song = resolve_song(args.query, mb=mb)
    print_resolved_song(song)

    kinds = ("gp", "tab") if args.kind == "all" else (args.kind,)
    searcher = WebSearchDiscovery(enabled=True)
    results = searcher.search(song, kinds=kinds, limit=args.limit)
    if not results:
        print("[search] no review links found.")
        return False
    print_search_results(results)
    if args.download_first:
        if args.kind == "all":
            downloaded, _ = try_import_online(song, args.library, limit=args.limit, preferred_kind="gp")
            return bool(downloaded)
        return bool(download_result(song, results[0], args.library))
    return True


def download(args):
    if _looks_like_url(args.query):
        return bool(download_url(args.query, args.library, kind=args.kind))

    mb = MusicBrainzResolver(enabled=args.online)
    song = resolve_song(args.query, mb=mb)
    print_resolved_song(song)

    kinds = ("gp", "tab") if args.kind == "all" else (args.kind,)
    searcher = WebSearchDiscovery(enabled=True)
    results = searcher.search(song, kinds=kinds, limit=args.limit)
    if not results:
        print("[search] no review links found.")
        return False
    if args.kind == "all":
        downloaded, collected = try_import_online(song, args.library, limit=args.limit, preferred_kind="gp")
        if downloaded:
            return True
        print("[download] no importable GP or tab result found.")
        return False

    print_search_results(results)

    index = max(0, args.result_index - 1)
    if index >= len(results):
        print(f"[download] result index {args.result_index} is out of range.")
        return False
    return bool(download_result(song, results[index], args.library))


def image(args):
    label = args.title or _suggested_name_from_images(args.images)

    if getattr(args, "ai", False):
        print(f"[ai] parsing {len(args.images)} image(s) with Claude vision ...")
        try:
            piece = parse_tab_images_with_vision(
                args.images,
                title=args.title or label,
                artist=args.artist,
                tempo=args.tempo,
            )
            print(f"[build] vision AI -> {piece.provenance['beats']} beat(s), "
                  f"{piece.provenance['images']} image(s), tuning {piece.tuning}")
            os.makedirs(args.out, exist_ok=True)
            safe = _safe_output_stem(
                f"{args.artist} - {args.title}" if args.artist and args.title else label
            )
            out_path = os.path.join(args.out, f"{safe or 'output'}.gp5")
            write_gp5(piece, out_path)
            print(f"[done] built GP from vision AI -> {out_path}")
            return out_path
        except Exception as exc:
            print(f"[ai] vision path failed: {exc}; falling back to OCR pipeline ...")

    try:
        text = ocr_tab_images(args.images, psm=args.psm, lang=args.lang)
    except Exception as exc:
        print(f"[ocr] {exc}")
        return False

    if args.print_ocr:
        print("[ocr] extracted text:")
        print(text)

    if args.ocr_out:
        with open(args.ocr_out, "w", encoding="utf-8") as handle:
            handle.write(text)
        print(f"[ocr] saved text -> {args.ocr_out}")

    parser_label = "OCR tab"
    try:
        piece = parse_tab(text, title=args.title or label, artist=args.artist, tempo=args.tempo)
        print(f"[build] OCR tab -> {piece.provenance['beats']} beats, "
              f"{piece.provenance['blocks']} block(s), tuning {piece.tuning}")
    except ValueError:
        print("[ocr] ASCII OCR did not produce tab lines; trying rendered tab parsing ...")
        try:
            piece = parse_rendered_tab_images(args.images, title=args.title or label,
                                             artist=args.artist, tempo=args.tempo,
                                             lang=args.lang,
                                             debug_dir=getattr(args, "debug_dir", None))
        except Exception as exc:
            print(f"[image] {exc}")
            return False
        parser_label = "rendered tab image"
        run_confidence = piece.provenance.get("run_confidence", 1.0)
        print(f"[build] rendered tab image -> {piece.provenance['beats']} beats, "
              f"{piece.provenance['images']} image(s), tuning {piece.tuning}, "
              f"confidence {run_confidence:.2f}")
        if run_confidence < CONFIDENCE_LOW:
            print(
                f"[error] parse confidence too low ({run_confidence:.2f} < {CONFIDENCE_LOW}); "
                "not writing GP — review debug artifacts and re-import.",
                file=sys.stderr,
            )
            return False
        if run_confidence < CONFIDENCE_HIGH:
            print(
                f"[warn] parse confidence is medium ({run_confidence:.2f}); "
                "GP written but accuracy is uncertain — review the output carefully.",
                file=sys.stderr,
            )

    os.makedirs(args.out, exist_ok=True)
    safe = _safe_output_stem(f"{args.artist} - {args.title}" if args.artist and args.title else label)
    out_path = os.path.join(args.out, f"{safe or 'output'}.gp5")
    write_gp5(piece, out_path)
    print(f"[done] built GP from {parser_label} -> {out_path}")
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
    f.add_argument("--online-gp-index", default=None,
                   help="JSON catalog URL/path for permitted online GP files")
    f.add_argument("--online-tab-index", default=None,
                   help="JSON catalog URL/path for permitted online tabs")
    f.add_argument("--search-web", action="store_true",
                   help="on online fetch failure, print review-only web search links")
    f.add_argument("--search-limit", type=int, default=5,
                   help="max number of review links to print when web search is enabled")
    f.add_argument("--demucs", action="store_true",
                   help="use Demucs guitar separation before refinement")
    f.set_defaults(func=fetch)

    h = sub.add_parser("history", help="show recent runs")
    h.add_argument("-n", type=int, default=10)
    h.set_defaults(func=history)

    s = sub.add_parser("search", help="search the web for review-only GP/tab links")
    s.add_argument("query", help='song name, e.g. "artist - title"')
    s.add_argument("--online", action="store_true",
                   help="enable MusicBrainz correction before searching")
    s.add_argument("--kind", choices=["all", "gp", "tab"], default="all")
    s.add_argument("--limit", type=int, default=5)
    s.add_argument("--download-first", action="store_true",
                   help="try to download the first search result into the library")
    s.add_argument("--library", default="library",
                   help="destination folder when --download-first is used")
    s.set_defaults(func=search)

    d = sub.add_parser("download", help="search and download a result into the library")
    d.add_argument("query", help='song name, e.g. "artist - title"')
    d.add_argument("--online", action="store_true",
                   help="enable MusicBrainz correction before searching")
    d.add_argument("--kind", choices=["all", "gp", "tab"], default="all")
    d.add_argument("--limit", type=int, default=5)
    d.add_argument("--result-index", type=int, default=1,
                   help="1-based result index to download after searching")
    d.add_argument("--library", default="library",
                   help="destination folder for the downloaded file")
    d.set_defaults(func=download)

    i = sub.add_parser("image", help="OCR screenshot(s) of ASCII tab and build a GP file")
    i.add_argument("images", nargs="+", help="one or more screenshot image paths")
    i.add_argument("--title", default=None, help="song title to use in the output GP")
    i.add_argument("--artist", default=None, help="artist to use in the output GP")
    i.add_argument("--tempo", type=int, default=120, help="placeholder tempo for the generated GP")
    i.add_argument("--psm", type=int, default=6, help="Tesseract page segmentation mode")
    i.add_argument("--lang", default="eng", help="Tesseract language code")
    i.add_argument("--out", default="output", help="output folder for the generated GP")
    i.add_argument("--ocr-out", default=None, help="optional path to save extracted OCR text")
    i.add_argument("--print-ocr", action="store_true", help="print extracted OCR text before parsing")
    i.add_argument("--debug-dir", default=None,
                   help="write per-image annotated PNGs and JSON debug dumps to this directory")
    i.add_argument("--ai", action="store_true",
                   help="use Claude vision API for tab extraction (requires ANTHROPIC_API_KEY)")
    i.set_defaults(func=image)

    args = p.parse_args(argv)
    logging.basicConfig(
        level=logging.INFO if args.verbose else logging.WARNING,
        format="  %(levelname)s %(name)s: %(message)s",
    )
    return args.func(args)


if __name__ == "__main__":
    sys.exit(0 if main() else 1)
