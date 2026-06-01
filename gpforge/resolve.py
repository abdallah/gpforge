"""Resolve a free-text song query into a normalized ResolvedSong.

Tries MusicBrainz (open API) for canonical title/artist/tempo/duration, caches
the result, and falls back to treating the raw query as the title when offline
or unmatched. The resolved tempo/duration become ground-truth signals for the
GP quality gate and rhythm quantization downstream.
"""
from __future__ import annotations

import re
from typing import Optional

from .cache import Cache
from .models import ResolvedSong
from .sources.online import MusicBrainzResolver, format_song_label, score_song_match


def _raw_song(query: str, *, alternatives=None) -> ResolvedSong:
    if " - " in query:
        artist, title = query.split(" - ", 1)
        return ResolvedSong(
            title=title.strip(),
            artist=artist.strip(),
            source="raw",
            alternatives=list(alternatives or []),
        )
    return ResolvedSong(title=query.strip(), source="raw", alternatives=list(alternatives or []))


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def resolve_song(query: str, cache: Optional[Cache] = None,
                 mb: Optional[MusicBrainzResolver] = None) -> ResolvedSong:
    if cache:
        row = cache.get_song(query)
        if row and score_song_match(query, row["artist"], row["title"]) >= MusicBrainzResolver.AUTO_ACCEPT_SCORE:
            return ResolvedSong(
                title=row["title"], artist=row["artist"], tempo=row["tempo"],
                duration_s=row["duration_s"], mbid=row["mbid"], source="cache",
            )

    mb = mb or MusicBrainzResolver()
    data = mb.resolve(query)
    if data and data.get("accepted", True):
        label = format_song_label(data.get("title"), data.get("artist"))
        song = ResolvedSong(
            title=data["title"], artist=data.get("artist"),
            duration_s=data.get("duration_s"), mbid=data.get("mbid"),
            source="musicbrainz", alternatives=data.get("alternatives", []),
            corrected_from=query if _norm(label) != _norm(query) else None,
        )
    else:
        song = _raw_song(query, alternatives=(data or {}).get("alternatives", []))

    if cache:
        cache.put_song(query, song)
    return song
