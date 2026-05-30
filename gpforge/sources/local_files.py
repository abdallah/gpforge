"""Local library adapter -- fully functional, no network.

Scans one or more local folders for material matching the requested song:
  * Guitar Pro files: .gp3 .gp4 .gp5 .gpx .gp
  * tabs: .txt .tab
  * audio: .mp3 .wav .m4a .flac .ogg
Matching is fuzzy on the filename. This is the adapter you actually rely on for
a "bring your own sources" personal setup, and it's what the demo uses.
"""
from __future__ import annotations

import os
import re
from difflib import SequenceMatcher
from typing import List

from ..models import Candidate, ResolvedSong
from .base import SourceAdapter

_GP_EXT = {".gp3", ".gp4", ".gp5", ".gpx", ".gp"}
_TAB_EXT = {".txt", ".tab"}
_AUDIO_EXT = {".mp3", ".wav", ".m4a", ".flac", ".ogg", ".mp4"}


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def _similarity(a: str, b: str) -> float:
    a, b = _norm(a), _norm(b)
    if not a or not b:
        return 0.0
    # token overlap blended with sequence ratio
    ta, tb = set(a.split()), set(b.split())
    overlap = len(ta & tb) / max(1, len(ta | tb))
    seq = SequenceMatcher(None, a, b).ratio()
    return 0.6 * overlap + 0.4 * seq


class LocalFilesAdapter(SourceAdapter):
    name = "local_files"
    provides = ("gp", "tab", "audio")

    def __init__(self, roots, threshold: float = 0.35):
        self.roots = [roots] if isinstance(roots, str) else list(roots)
        self.threshold = threshold

    def search(self, song: ResolvedSong) -> List[Candidate]:
        out: List[Candidate] = []
        targets = [song.title]
        if song.artist:
            targets.append(f"{song.artist} {song.title}")
        for root in self.roots:
            if not os.path.isdir(root):
                continue
            for dirpath, _, files in os.walk(root):
                for fn in files:
                    ext = os.path.splitext(fn)[1].lower()
                    kind = ("gp" if ext in _GP_EXT else
                            "tab" if ext in _TAB_EXT else
                            "audio" if ext in _AUDIO_EXT else None)
                    if not kind:
                        continue
                    stem = os.path.splitext(fn)[0]
                    conf = max(_similarity(t, stem) for t in targets)
                    if conf < self.threshold:
                        continue
                    path = os.path.join(dirpath, fn)
                    cand = Candidate(kind=kind, source_name=self.name,
                                     confidence=round(conf, 3), path=path)
                    if kind == "tab":
                        try:
                            with open(path, "r", encoding="utf-8", errors="replace") as f:
                                cand.text = f.read()
                        except Exception:
                            pass
                    out.append(cand)
        return out
