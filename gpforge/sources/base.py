"""Source-adapter interface.

Every place we look for material implements ``SourceAdapter.search`` and returns
``Candidate`` objects. Adapters are intentionally dumb: they find and score
relevance, they do NOT decide what to do with results -- that's the
orchestrator's job. This keeps adding a new source (a new tab site, a local
folder, an API) to writing one small class.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import List

from ..models import Candidate, ResolvedSong


class SourceAdapter(ABC):
    name: str = "base"
    # which kinds this adapter can return: subset of {'gp','tab','audio'}
    provides: tuple = ()
    # set False for adapters that need network/credentials not configured
    enabled: bool = True

    @abstractmethod
    def search(self, song: ResolvedSong) -> List[Candidate]:
        ...

    def __repr__(self) -> str:  # pragma: no cover
        state = "on" if self.enabled else "off"
        return f"<{self.name} {self.provides} {state}>"
