"""The GP quality gate.

Given a Guitar Pro file (any of gp3/4/5 that PyGuitarPro can read), produce a
0..100 score and a human-readable breakdown. The orchestrator keeps an existing
GP file only if it scores above a threshold; otherwise it falls through to
building one from a tab.

"Good" is heuristic by design -- this is a personal tool, not a grading service.
The signals are cheap, explainable, and tuned to catch the usual junk:
auto-generated all-quarter-note transcriptions, empty/stub files, wrong
instrument, or wildly wrong length vs. the known recording.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

import guitarpro as gp

from .models import ResolvedSong, STANDARD_TUNING


@dataclass
class GPScore:
    total: float = 0.0
    breakdown: dict = field(default_factory=dict)
    notes: list = field(default_factory=list)

    @property
    def verdict(self) -> str:
        return "keep" if self.total >= 60 else "reject"


def _count_notes(track) -> int:
    return sum(len(b.notes) for m in track.measures for v in m.voices for b in v.beats)


def _duration_variety(track) -> float:
    """Fraction in (0,1]; ~0 means every beat is the same duration (suspicious)."""
    durs = [b.duration.value for m in track.measures for v in m.voices
            for b in v.beats if b.notes]
    if not durs:
        return 0.0
    return len(set(durs)) / min(len(durs), 6)  # cap so 6+ distinct = full marks


def _looks_like_guitar(track) -> bool:
    if len(track.strings) not in (6, 7, 12):
        return False
    try:
        # MIDI program 24-31 is the guitar family
        return 24 <= track.channel.instrument <= 31 or len(track.strings) == 6
    except Exception:
        return len(track.strings) == 6


def score_gp_file(path: str, song: Optional[ResolvedSong] = None) -> GPScore:
    s = GPScore()
    try:
        parsed = gp.parse(path)
    except Exception as e:  # unreadable / corrupt
        s.notes.append(f"parse failed: {e}")
        return s

    # 1. parses cleanly (20)
    s.breakdown["parses"] = 20
    s.notes.append("parsed OK")

    if not parsed.tracks:
        s.notes.append("no tracks")
        s.total = sum(s.breakdown.values())
        return s

    # pick the most note-dense guitar-ish track
    guitar_tracks = [t for t in parsed.tracks if _looks_like_guitar(t)]
    track = max(guitar_tracks or parsed.tracks, key=_count_notes)

    # 2. has a guitar track (15)
    if guitar_tracks:
        s.breakdown["guitar_track"] = 15
        s.notes.append(f"guitar track: '{track.name}', {len(track.strings)} strings")
    else:
        s.breakdown["guitar_track"] = 0
        s.notes.append("no obvious guitar track")

    # 3. has content (20) -- scaled by note count up to 200 notes
    n_notes = _count_notes(track)
    s.breakdown["content"] = min(20, n_notes / 10)
    s.notes.append(f"{n_notes} notes across {len(track.measures)} measures")

    # 4. rhythm richness (25) -- the big tell for auto-generated junk
    variety = _duration_variety(track)
    s.breakdown["rhythm"] = round(25 * variety, 1)
    if variety < 0.2:
        s.notes.append("rhythm looks degenerate (near-uniform durations)")
    else:
        s.notes.append(f"rhythm variety score {variety:.2f}")

    # 5. tempo present and sane (10)
    s.breakdown["tempo"] = 10 if 30 <= parsed.tempo <= 320 else 0
    s.notes.append(f"tempo {parsed.tempo} bpm")

    # 6. length plausibility vs metadata (10)
    if song and song.duration_s:
        # crude: measures * 4 beats / (tempo/60) seconds
        est = len(track.measures) * 4 / max(1, parsed.tempo / 60)
        ratio = min(est, song.duration_s) / max(est, song.duration_s)
        s.breakdown["length"] = round(10 * ratio, 1)
        s.notes.append(f"length est {est:.0f}s vs known {song.duration_s:.0f}s")
    else:
        s.breakdown["length"] = 5  # neutral credit when we can't check
        s.notes.append("length not checked (no reference duration)")

    s.total = round(sum(s.breakdown.values()), 1)
    return s
