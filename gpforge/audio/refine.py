"""Audio-driven rhythm refinement (Mode 1).

The tab gives us pitches; the audio gives us timing. This module trusts the
tab's notes and uses a reference recording only to recover rhythm:

  1. (optional) thin the mix with Demucs so the guitar dominates
  2. detect tempo + onsets with librosa
  3. map the tab's beat sequence onto detected onsets in order
  4. derive each beat's duration from inter-onset intervals, quantized to the
     tempo grid, and rewrite the Piece durations + tempo

This is the tractable, high-value refinement: because the note sequence is a
strong prior, it's alignment, not blind transcription. A fuller version would
synthesize the tab to MIDI and DTW-align it against the audio; the hook for
that is marked below. Everything degrades gracefully: no librosa -> no-op with
a clear message; onset/beat mismatch -> fall back to a uniform tempo grid.

Optional deps:  pip install "gpforge[audio]"   (librosa, soundfile)
Optional Demucs: pip install demucs            (heavy; torch)
"""
from __future__ import annotations

import logging
import math
from typing import List, Optional

from ..models import Piece

log = logging.getLogger("gpforge.audio")

# allowed note values for quantization (whole..32nd)
_NOTE_VALUES = [1, 2, 4, 8, 16, 32]


def _have_librosa() -> bool:
    try:
        import librosa  # noqa: F401
        return True
    except Exception:
        return False


def _quantize_to_value(beat_dur_s: float, sec_per_quarter: float):
    """Return (note_value, dotted) closest to a duration in seconds."""
    quarters = beat_dur_s / sec_per_quarter
    best, best_err = (4, False), float("inf")
    for v in _NOTE_VALUES:
        for dotted in (False, True):
            q = (4 / v) * (1.5 if dotted else 1.0)
            err = abs(q - quarters)
            if err < best_err:
                best_err, best = err, (v, dotted)
    return best


def _maybe_demucs(audio_path: str, use_demucs: bool) -> str:
    if not use_demucs:
        return audio_path
    # Hook: run `demucs -n htdemucs_6s --two-stems=guitar <audio>` and return the
    # separated guitar stem path. Left opt-in because torch is a heavy dependency.
    log.info("Demucs separation requested but not wired in this build; using mix.")
    return audio_path


def refine_rhythm(piece: Piece, audio_path: str, *,
                  use_demucs: bool = False) -> Piece:
    if not _have_librosa():
        log.warning("librosa not installed -- skipping audio refinement. "
                    'Install with: pip install "gpforge[audio]"')
        piece.provenance["audio_refine"] = "skipped (librosa missing)"
        return piece

    import librosa
    import numpy as np

    path = _maybe_demucs(audio_path, use_demucs)
    y, sr = librosa.load(path, mono=True)

    tempo, beat_frames = librosa.beat.beat_track(y=y, sr=sr)
    tempo = float(np.atleast_1d(tempo)[0])
    onset_frames = librosa.onset.onset_detect(y=y, sr=sr, backtrack=True)
    onset_times = librosa.frames_to_time(onset_frames, sr=sr)

    piece.tempo = int(round(tempo)) if 30 <= tempo <= 320 else piece.tempo
    sec_per_quarter = 60.0 / piece.tempo

    n_beats = len(piece.beats)
    log.info("detected tempo=%.1f bpm, %d onsets for %d tab beats",
             tempo, len(onset_times), n_beats)

    # Mode-1 core: assign durations from inter-onset intervals when the onset
    # count is close enough to the beat count to map in order.
    if n_beats >= 2 and abs(len(onset_times) - n_beats) <= max(2, n_beats * 0.25):
        usable = onset_times[:n_beats]
        for i in range(len(usable) - 1):
            dur_s = float(usable[i + 1] - usable[i])
            if dur_s <= 0:
                continue
            value, dotted = _quantize_to_value(dur_s, sec_per_quarter)
            piece.beats[i].duration_value = value
            piece.beats[i].dotted = dotted
        # last beat: keep previous-ish duration
        if len(usable) >= 2:
            piece.beats[-1].duration_value = piece.beats[-2].duration_value
            piece.beats[-1].dotted = piece.beats[-2].dotted
        piece.rhythm_confidence = 0.7
        piece.provenance["audio_refine"] = {
            "method": "onset-interval-quantize", "tempo": piece.tempo,
            "onsets": int(len(onset_times)),
        }
    else:
        # fall back: at least lock the tempo; keep uniform placeholder durations
        piece.rhythm_confidence = 0.3
        piece.provenance["audio_refine"] = {
            "method": "tempo-only (onset/beat count mismatch)",
            "tempo": piece.tempo, "onsets": int(len(onset_times)),
        }
        log.info("onset/beat counts too far apart; locked tempo only. "
                 "Upgrade path: synthesize tab -> MIDI and DTW-align.")
    return piece
