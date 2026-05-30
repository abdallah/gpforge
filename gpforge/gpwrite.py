"""Write a ``Piece`` to a Guitar Pro 5 (.gp5) file.

Encodes the hard-won invariants discovered against PyGuitarPro:
  * each MeasureHeader needs an explicit ``start`` (prev.start + prev.length)
  * each Beat needs an explicit cumulative ``start`` in ticks
  * each Beat needs ``status = BeatStatus.normal`` or the reader drops it
PyGuitarPro writes GP3/4/5 (not the newest .gp7 container); .gp5 imports cleanly
into Guitar Pro, TuxGuitar, and MuseScore.
"""
from __future__ import annotations

import copy
from typing import List

import guitarpro as gp

from .models import BeatEv, Piece

_QUARTER = gp.Duration.quarterTime  # 960 ticks


def _duration_ticks(value: int, dotted: bool) -> int:
    base = _QUARTER * 4 // value          # whole=3840, quarter=960, eighth=480...
    return base + base // 2 if dotted else base


def _pack_measures(piece: Piece, beats_per_bar_ticks: int) -> List[List[BeatEv]]:
    """Greedily pack beat events into 4/4-length bars by tick budget."""
    bars, cur, used = [], [], 0
    for be in piece.beats:
        t = _duration_ticks(be.duration_value, be.dotted)
        if used + t > beats_per_bar_ticks and cur:
            bars.append(cur); cur, used = [], 0
        cur.append(be); used += t
    if cur:
        bars.append(cur)
    return bars or [[]]


def build_song(piece: Piece) -> gp.Song:
    song = gp.Song()
    song.title = piece.title
    song.artist = piece.artist or ""
    song.tempo = int(piece.tempo)

    track = song.tracks[0]
    track.name = "Guitar"
    # set tuning: strings list, string 1 (high e) first
    track.strings = [gp.GuitarString(number=i + 1, value=v)
                     for i, v in enumerate(piece.tuning)]

    bar_ticks = _QUARTER * 4  # 4/4
    bars = _pack_measures(piece, bar_ticks)

    # build measure headers with explicit starts
    base_header = song.measureHeaders[0]
    headers = [base_header]
    for n in range(1, len(bars)):
        h = gp.MeasureHeader(number=n + 1)
        h.timeSignature = copy.deepcopy(base_header.timeSignature)
        h.start = headers[-1].start + headers[-1].length
        headers.append(h)
    song.measureHeaders = headers
    track.measures = [gp.Measure(track, h) for h in headers]

    for bar_beats, measure in zip(bars, track.measures):
        voice = measure.voices[0]
        voice.beats = []
        start = measure.header.start
        for be in bar_beats:
            dur = gp.Duration(value=be.duration_value, isDotted=be.dotted)
            beat = gp.Beat(voice, duration=dur)
            beat.start = start
            beat.status = gp.BeatStatus.rest if be.rest else gp.BeatStatus.normal
            beat.notes = []
            if not be.rest:
                for ne in be.notes:
                    ntype = gp.NoteType.dead if ne.dead else gp.NoteType.normal
                    beat.notes.append(
                        gp.Note(beat, value=max(0, ne.fret),
                                string=ne.string, type=ntype)
                    )
            voice.beats.append(beat)
            start += dur.time
    return song


def write_gp5(piece: Piece, out_path: str) -> str:
    if not out_path.endswith(".gp5"):
        out_path += ".gp5"
    song = build_song(piece)
    gp.write(song, out_path)
    return out_path
