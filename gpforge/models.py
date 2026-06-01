"""Internal data model shared across the pipeline.

The model is deliberately small and format-neutral. Source adapters produce
``Candidate`` objects; the tab parser produces a ``Piece``; the GP writer
consumes a ``Piece``. Nothing here depends on PyGuitarPro or librosa so the
model stays importable even when optional deps are missing.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional

# Standard guitar tuning as MIDI pitches of the OPEN strings, ordered
# string 1 (high e) .. string 6 (low E). This matches PyGuitarPro's numbering.
STANDARD_TUNING = [64, 59, 55, 50, 45, 40]


@dataclass
class ResolvedSong:
    """A normalized identity for the requested piece."""
    title: str
    artist: Optional[str] = None
    tempo: Optional[int] = None          # BPM, if known from metadata
    duration_s: Optional[float] = None   # recording length, if known
    mbid: Optional[str] = None           # MusicBrainz recording id, if resolved
    source: str = "input"                # where the identity came from
    alternatives: List[str] = field(default_factory=list)
    corrected_from: Optional[str] = None

    @property
    def label(self) -> str:
        return f"{self.artist} - {self.title}" if self.artist else self.title


@dataclass
class Candidate:
    """One thing a source adapter found that might help build the GP file."""
    kind: str                 # 'gp' | 'tab' | 'audio'
    source_name: str          # adapter that produced it
    confidence: float         # 0..1 adapter's own guess at relevance
    path: Optional[str] = None        # local path if materialized
    url: Optional[str] = None         # remote location if not fetched
    text: Optional[str] = None        # tab text, if kind == 'tab'
    meta: dict = field(default_factory=dict)

    def __repr__(self) -> str:  # pragma: no cover - cosmetic
        loc = self.path or self.url or "<inline>"
        return f"Candidate({self.kind}, {self.source_name}, conf={self.confidence:.2f}, {loc})"


@dataclass
class SearchResult:
    title: str
    url: str
    snippet: Optional[str] = None
    source_name: str = "web_search"
    confidence: float = 0.0
    kind: str = "web"


@dataclass
class NoteEv:
    string: int               # 1..6, string 1 = high e
    fret: int
    dead: bool = False        # x / muted
    techniques: List[str] = field(default_factory=list)  # 'h','p','b','/','\\','~'


@dataclass
class BeatEv:
    notes: List[NoteEv] = field(default_factory=list)
    duration_value: int = 8   # 1=whole,2=half,4=quarter,8=eighth,16=sixteenth
    dotted: bool = False
    rest: bool = False


@dataclass
class Piece:
    title: str = "Untitled"
    artist: Optional[str] = None
    tempo: int = 120
    tuning: List[int] = field(default_factory=lambda: list(STANDARD_TUNING))
    beats: List[BeatEv] = field(default_factory=list)
    # rhythm_confidence reflects how much we trust durations:
    #   0.0 = pure placeholder (tab gave us no rhythm)
    #   higher = refined against audio
    rhythm_confidence: float = 0.0
    provenance: dict = field(default_factory=dict)
