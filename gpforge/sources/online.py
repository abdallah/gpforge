"""Online source adapters.

These show exactly where remote fetching plugs in. They are DISABLED by default
because (a) this sandbox has no route to these hosts and (b) on a real machine
each one carries its own terms-of-service considerations you should decide on
deliberately for personal use. Enable them by passing ``enabled=True`` and, for
real use, implementing the marked fetch sections.

Design contract is identical to every other adapter: return scored Candidates.
The orchestrator neither knows nor cares whether a candidate came from disk or
the network.
"""
from __future__ import annotations

import logging
from typing import List

from ..models import Candidate, ResolvedSong
from .base import SourceAdapter

log = logging.getLogger("gpforge.sources.online")


class MusicBrainzResolver:
    """Not a SourceAdapter -- a metadata resolver used by resolve.py.

    Uses the public MusicBrainz API (open, rate-limited, no scraping). Kept here
    so all network code lives together. Falls back gracefully when offline.
    """
    API = "https://musicbrainz.org/ws/2/recording"

    def __init__(self, enabled: bool = True, user_agent: str = "gpforge/0.1 (personal)"):
        self.enabled = enabled
        self.user_agent = user_agent

    def resolve(self, query: str):
        if not self.enabled:
            return None
        try:
            import requests
        except ImportError:
            log.warning("requests not installed; skipping MusicBrainz")
            return None
        try:
            r = requests.get(
                self.API,
                params={"query": query, "fmt": "json", "limit": 1},
                headers={"User-Agent": self.user_agent},
                timeout=8,
            )
            r.raise_for_status()
            recs = r.json().get("recordings", [])
            if not recs:
                return None
            rec = recs[0]
            artist = None
            if rec.get("artist-credit"):
                artist = rec["artist-credit"][0].get("name")
            dur = rec.get("length")
            return {
                "title": rec.get("title", query),
                "artist": artist,
                "duration_s": (dur / 1000.0) if dur else None,
                "mbid": rec.get("id"),
            }
        except Exception as e:
            log.info("MusicBrainz lookup failed (%s); using raw query", e)
            return None


class OnlineGPAdapter(SourceAdapter):
    """Find existing Guitar Pro files via an online catalog/API.

    Plug a permitted source here (e.g. a site with an API, or your own synced
    store). Implement _fetch_candidates to return remote Candidates with
    kind='gp' and a populated .path (after downloading to a temp file) or .url.
    """
    name = "online_gp"
    provides = ("gp",)
    enabled = False

    def search(self, song: ResolvedSong) -> List[Candidate]:
        if not self.enabled:
            log.debug("%s disabled", self.name)
            return []
        return self._fetch_candidates(song)

    def _fetch_candidates(self, song: ResolvedSong) -> List[Candidate]:  # pragma: no cover
        raise NotImplementedError(
            "Implement the fetch against your chosen permitted GP source, "
            "download matches to a temp path, and return kind='gp' Candidates."
        )


class OnlineTabAdapter(SourceAdapter):
    """Find ASCII tabs online. Same contract; returns kind='tab' with .text."""
    name = "online_tab"
    provides = ("tab",)
    enabled = False

    def search(self, song: ResolvedSong) -> List[Candidate]:
        if not self.enabled:
            log.debug("%s disabled", self.name)
            return []
        return self._fetch_candidates(song)

    def _fetch_candidates(self, song: ResolvedSong) -> List[Candidate]:  # pragma: no cover
        raise NotImplementedError(
            "Implement the fetch against your chosen permitted tab source and "
            "return kind='tab' Candidates with .text populated."
        )


class OnlineAudioAdapter(SourceAdapter):
    """Locate a reference recording you have rights to analyze.

    For personal use, prefer pointing this at audio you already own. Returns
    kind='audio' Candidates with a local .path after acquisition.
    """
    name = "online_audio"
    provides = ("audio",)
    enabled = False

    def search(self, song: ResolvedSong) -> List[Candidate]:
        if not self.enabled:
            log.debug("%s disabled", self.name)
            return []
        return self._fetch_candidates(song)

    def _fetch_candidates(self, song: ResolvedSong) -> List[Candidate]:  # pragma: no cover
        raise NotImplementedError(
            "Implement acquisition of a reference recording you have rights to, "
            "save locally, and return kind='audio' Candidates with .path set."
        )
