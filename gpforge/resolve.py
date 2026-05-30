"""Resolve a free-text song query into a normalized ResolvedSong.

Tries MusicBrainz (open API) for canonical title/artist/tempo/duration, caches
the result, and falls back to treating the raw query as the title when offline
or unmatched. The resolved tempo/duration become ground-truth signals for the
GP quality gate and rhythm quantization downstream.
"""
from __future__ import annotations

from typing import Optional

from .cache import Cache
from .models import ResolvedSong
from .sources.online import MusicBrainzResolver


def resolve_song(query: str, cache: Optional[Cache] = None,
                 mb: Optional[MusicBrainzResolver] = None) -> ResolvedSong:
    if cache:
        row = cache.get_song(query)
        if row:
            return ResolvedSong(
                title=row["title"], artist=row["artist"], tempo=row["tempo"],
                duration_s=row["duration_s"], mbid=row["mbid"], source="cache",
            )

    mb = mb or MusicBrainzResolver()
    data = mb.resolve(query)
    if data:
        song = ResolvedSong(
            title=data["title"], artist=data.get("artist"),
            duration_s=data.get("duration_s"), mbid=data.get("mbid"),
            source="musicbrainz",
        )
    else:
        # offline / unmatched: split "artist - title" if present
        if " - " in query:
            artist, title = query.split(" - ", 1)
            song = ResolvedSong(title=title.strip(), artist=artist.strip(), source="raw")
        else:
            song = ResolvedSong(title=query.strip(), source="raw")

    if cache:
        cache.put_song(query, song)
    return song
