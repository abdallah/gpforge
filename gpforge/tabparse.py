"""ASCII guitar-tab parser.

Turns plain-text tab into a ``Piece`` of beat events. This recovers WHAT notes
are played and WHERE on the neck. It does NOT recover reliable rhythm -- ASCII
tabs barely encode duration. Every beat is emitted with a placeholder duration
(eighth note by default) and ``rhythm_confidence = 0.0``. The audio refinement
stage is what fixes timing later.

Handled:
  * blocks of 6 string-lines (multiple stacked sections are read top-to-bottom)
  * 1- and 2-digit frets
  * 'x' dead/muted notes
  * common technique glyphs (h p b / \\ ~) recorded on the note, non-fatal
Tuning is read from line labels when present (e B G D A E), else standard.
"""
from __future__ import annotations

import html
import re
from typing import List, Optional

from .models import BeatEv, NoteEv, Piece, STANDARD_TUNING

# Map a tab-line label letter to an open-string MIDI pitch (rough, octave-naive).
_NOTE_TO_MIDI = {"e": 64, "b": 59, "g": 55, "d": 50, "a": 45, "E": 40}
_TECHNIQUE_CHARS = set("hpb/\\~")
_FRET_RUN = re.compile(r"\d+")

# A line that looks like tablature: mostly dashes/digits/technique glyphs,
# usually with a leading string label and a '|'.
_TABLINE = re.compile(r"^\s*[eEbBgGdDaA]?\s*\|?[-\dxXhpb/\\~()\s|]+$")


def _normalize_tab_text(text: str) -> str:
    normalized = html.unescape(text)
    for dash in ("\u2014", "\u2013", "\u2212"):
        normalized = normalized.replace(dash, "-")
    return normalized.replace("\xa0", " ")


def _split_compound_fret_run(run: str, *, max_fret: int = 36) -> str:
    if len(run) <= 2:
        return run

    chunks = []
    index = 0
    while index < len(run):
        remaining = len(run) - index
        if remaining >= 2:
            pair = int(run[index:index + 2])
            if pair <= max_fret and (remaining == 2 or len(run) > 3):
                chunks.append(run[index:index + 2])
                index += 2
                continue
        chunks.append(run[index])
        index += 1
    return "-".join(chunks)


def _normalize_tab_body(body: str) -> str:
    return re.sub(r"\d{3,}", lambda match: _split_compound_fret_run(match.group()), body)


def _is_tab_line(line: str) -> bool:
    s = line.strip()
    if len(s) < 4:
        return False
    if "-" not in s:
        return False
    # must be dominated by tab characters
    body = re.sub(r"^[eEbBgGdDaA]\s*\|", "", s)
    allowed = set("-0123456789xXhpb/\\~()| .")
    ratio = sum(c in allowed for c in body) / max(1, len(body))
    return ratio > 0.9 and "-" in body


def _find_blocks(text: str) -> List[List[str]]:
    """Return groups of 6 consecutive tab-lines."""
    lines = text.splitlines()
    blocks, current = [], []
    for ln in lines:
        if _is_tab_line(ln):
            current.append(ln)
        else:
            if len(current) >= 6:
                blocks.append(current[:6])
            current = []
    if len(current) >= 6:
        blocks.append(current[:6])
    return blocks


def _strip_label(line: str):
    """Return (label_letter_or_None, body_string aligned to a common origin)."""
    m = re.match(r"^\s*([eEbBgGdDaA])?\s*\|?", line)
    label = None
    if m and m.group(1):
        label = m.group(1)
    # cut everything up to and including the first '|' if present, else the label
    if "|" in line:
        body = line.split("|", 1)[1]
    else:
        body = line[m.end():] if m else line
    return label, body


def _tuning_from_block(block: List[str]) -> List[int]:
    tuning = []
    for ln in block:
        label, _ = _strip_label(ln)
        if label in _NOTE_TO_MIDI:
            tuning.append(_NOTE_TO_MIDI[label])
    return tuning if len(tuning) == 6 else list(STANDARD_TUNING)


def _parse_block(block: List[str], default_duration: int) -> List[BeatEv]:
    """Read a 6-line block column-by-column into beat events."""
    bodies = [_normalize_tab_body(_strip_label(ln)[1]) for ln in block]
    width = max(len(b) for b in bodies)
    bodies = [b.ljust(width) for b in bodies]

    beats: List[BeatEv] = []
    col = 0
    while col < width:
        notes: List[NoteEv] = []
        consumed = 1
        for si, body in enumerate(bodies):
            ch = body[col]
            string_no = si + 1  # line 0 = string 1 (high e)
            if ch in "xX":
                notes.append(NoteEv(string=string_no, fret=0, dead=True))
            elif ch.isdigit():
                # capture a multi-digit fret starting here
                run = _FRET_RUN.match(body[col:])
                fret = int(run.group()) if run else int(ch)
                consumed = max(consumed, run.end() if run else 1)
                # collect any trailing technique glyphs touching this note
                techs = []
                j = col + (run.end() if run else 1)
                while j < width and body[j] in _TECHNIQUE_CHARS:
                    techs.append(body[j]); j += 1
                notes.append(NoteEv(string=string_no, fret=fret, techniques=techs))
        if notes:
            beats.append(BeatEv(notes=notes, duration_value=default_duration))
        col += consumed
    return beats


def parse_tab(text: str, *, title: str = "Untitled",
              artist: Optional[str] = None, tempo: int = 120,
              default_duration: int = 8) -> Piece:
    text = _normalize_tab_text(text)
    blocks = _find_blocks(text)
    if not blocks:
        raise ValueError("No recognizable 6-line tab blocks found in input.")

    tuning = _tuning_from_block(blocks[0])
    beats: List[BeatEv] = []
    for blk in blocks:
        beats.extend(_parse_block(blk, default_duration))

    return Piece(
        title=title, artist=artist, tempo=tempo, tuning=tuning, beats=beats,
        rhythm_confidence=0.0,
        provenance={"parser": "ascii-tab", "blocks": len(blocks), "beats": len(beats)},
    )
