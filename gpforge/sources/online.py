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
import json
import os
import re
import tempfile
from html import unescape
from html.parser import HTMLParser
from difflib import SequenceMatcher
from typing import List, Optional, Tuple
from urllib.parse import parse_qs, unquote, urljoin, urlparse

from ..models import Candidate, ResolvedSong, SearchResult
from .base import SourceAdapter

log = logging.getLogger("gpforge.sources.online")

_GP_EXT = {".gp3", ".gp4", ".gp5", ".gpx", ".gp"}
_TAB_EXT = {".txt", ".tab"}


class _DuckDuckGoResultsParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.results = []
        self._current = None
        self._capture_title = False
        self._capture_snippet = False

    def handle_starttag(self, tag, attrs):
        attrs_dict = dict(attrs)
        classes = attrs_dict.get("class", "")
        if tag == "a" and "result__a" in classes:
            self._current = {"title": "", "url": attrs_dict.get("href", ""), "snippet": ""}
            self._capture_title = True
        elif self._current and tag in {"a", "div"} and "result__snippet" in classes:
            self._capture_snippet = True

    def handle_endtag(self, tag):
        if tag == "a" and self._capture_title:
            self._capture_title = False
            if self._current and self._current["title"].strip() and self._current["url"]:
                self.results.append({
                    "title": self._current["title"].strip(),
                    "url": self._current["url"],
                    "snippet": self._current["snippet"].strip() or None,
                })
                self._current = None
        elif tag in {"a", "div"} and self._capture_snippet:
            self._capture_snippet = False

    def handle_data(self, data):
        if self._current and self._capture_title:
            self._current["title"] += data
        elif self._current and self._capture_snippet:
            self._current["snippet"] += data


class _HrefParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.hrefs = []

    def handle_starttag(self, tag, attrs):
        if tag != "a":
            return
        href = dict(attrs).get("href")
        if href:
            self.hrefs.append(href)


class _PreTextParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.blocks = []
        self._capture = False
        self._parts = []

    def handle_starttag(self, tag, attrs):
        if tag in {"pre", "code", "textarea"}:
            self._capture = True
            self._parts = []

    def handle_endtag(self, tag):
        if tag in {"pre", "code", "textarea"} and self._capture:
            self._capture = False
            block = "".join(self._parts).strip()
            if block:
                self.blocks.append(block)
            self._parts = []

    def handle_data(self, data):
        if self._capture:
            self._parts.append(data)


class _VisibleTextParser(HTMLParser):
    _BREAK_TAGS = {"br", "p", "div", "section", "article", "li", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "td", "th", "pre", "code", "textarea"}

    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag in self._BREAK_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self._BREAK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data):
        self.parts.append(data)

    def get_text(self):
        return "".join(self.parts)


def _norm(text: Optional[str]) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def _similarity(left: Optional[str], right: Optional[str]) -> float:
    left_norm, right_norm = _norm(left), _norm(right)
    if not left_norm or not right_norm:
        return 0.0
    collapsed_left = left_norm.replace(" ", "")
    collapsed_right = right_norm.replace(" ", "")
    collapsed_score = SequenceMatcher(None, collapsed_left, collapsed_right).ratio()
    left_tokens, right_tokens = set(left_norm.split()), set(right_norm.split())
    overlap = len(left_tokens & right_tokens) / max(1, len(left_tokens | right_tokens))
    seq = SequenceMatcher(None, left_norm, right_norm).ratio()
    return max(collapsed_score, 0.6 * overlap + 0.4 * seq)


def parse_song_query(query: str) -> Tuple[Optional[str], str]:
    if " - " in query:
        artist, title = query.split(" - ", 1)
        return artist.strip() or None, title.strip()
    return None, query.strip()


def format_song_label(title: Optional[str], artist: Optional[str]) -> str:
    if artist and title:
        return f"{artist} - {title}"
    return title or artist or "unknown"


def score_song_match(query: str, artist: Optional[str], title: Optional[str]) -> float:
    query_artist, query_title = parse_song_query(query)
    target_label = format_song_label(title, artist)
    label_score = _similarity(query, target_label)
    title_score = _similarity(query_title, title)
    if query_artist:
        artist_score = _similarity(query_artist, artist)
        score = 0.45 * label_score + 0.35 * title_score + 0.20 * artist_score
    else:
        score = 0.55 * label_score + 0.45 * title_score
    return round(min(score, 1.0), 3)


def _slug(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", _norm(text)).strip("-")
    return slug or "item"


def _decode_duckduckgo_url(url: str) -> str:
    parsed = urlparse(url)
    if parsed.netloc.endswith("duckduckgo.com") and parsed.path.startswith("/l/"):
        query = parse_qs(parsed.query)
        if query.get("uddg"):
            return unquote(query["uddg"][0])
    return url


def _matches_search_kind(kind: str, title: str, url: str, snippet: Optional[str]) -> bool:
    haystack = " ".join(filter(None, [title.lower(), url.lower(), (snippet or "").lower()]))
    if kind == "gp":
        return any(token in haystack for token in ["guitar pro", ".gp", "gp5", "gpx"])
    if kind == "tab":
        return any(token in haystack for token in [" tab", "tabs", "tablature", "ultimate-guitar"])
    return True


def _read_source(url: str, *, binary: bool = False, timeout: int = 10):
    parsed = urlparse(url)
    scheme = parsed.scheme.lower()
    if scheme in ("", "file"):
        path = unquote(parsed.path) if scheme == "file" else os.path.expanduser(url)
        mode = "rb" if binary else "r"
        kwargs = {} if binary else {"encoding": "utf-8", "errors": "replace"}
        with open(path, mode, **kwargs) as handle:
            return handle.read()
    import requests
    response = requests.get(url, timeout=timeout)
    response.raise_for_status()
    return response.content if binary else response.text


def _save_download(dest_dir: str, suggested_name: str, suffix: str, content, *, binary: bool):
    os.makedirs(dest_dir, exist_ok=True)
    path = os.path.join(dest_dir, f"{_slug(suggested_name)}{suffix}")
    mode = "wb" if binary else "w"
    kwargs = {} if binary else {"encoding": "utf-8"}
    with open(path, mode, **kwargs) as handle:
        handle.write(content)
    return path


def _looks_like_html_document(payload) -> bool:
    if isinstance(payload, bytes):
        sample = payload[:512].decode("utf-8", errors="ignore").lstrip().lower()
    else:
        sample = str(payload)[:512].lstrip().lower()
    return sample.startswith("<!doctype html") or sample.startswith("<html")


def _gp_suffix_for_content(content: bytes, fallback: str = ".gp5") -> str:
    if content.startswith(b"BCFZ"):
        return ".gpx"
    return fallback


def _html_to_text(html: str) -> str:
    parser = _VisibleTextParser()
    parser.feed(html)
    return parser.get_text()


def _looks_like_ascii_tab(text: str) -> bool:
    lines = [line.rstrip() for line in text.splitlines() if line.strip()]
    if len(lines) < 2:
        return False
    matches = 0
    for line in lines:
        compact = line.replace(" ", "")
        if re.match(r"^[eBGDAEbgdae]\|[-0-9xhpbo/\\~()]*\|?$", compact):
            matches += 1
    return matches >= 2


def _download_gp_from_url(url: str, dest_dir: str, suggested_name: str) -> Optional[Candidate]:
    parsed = urlparse(url)
    ext = os.path.splitext(parsed.path)[1].lower()
    if ext in _GP_EXT:
        content = _read_source(url, binary=True, timeout=15)
        if _looks_like_html_document(content):
            return None
        suffix = _gp_suffix_for_content(content, ext)
        path = _save_download(dest_dir, suggested_name, suffix, content, binary=True)
        return Candidate(kind="gp", source_name="web_download", confidence=1.0, path=path, url=url)

    if "download" in url.lower() or "gp_partitura_download" in url.lower():
        content = _read_source(url, binary=True, timeout=15)
        if not _looks_like_html_document(content):
            suffix = _gp_suffix_for_content(content)
            path = _save_download(dest_dir, suggested_name, suffix, content, binary=True)
            return Candidate(kind="gp", source_name="web_download", confidence=1.0, path=path, url=url)

    html = _read_source(url, timeout=15)
    parser = _HrefParser()
    parser.feed(html)
    hrefs = list(parser.hrefs)

    for match in re.findall(r'href="([^"]*(?:download|gp_partitura_download)[^"]*)"', html, flags=re.I):
        hrefs.append(match)

    for href in hrefs:
        target = urljoin(url, href)
        ext = os.path.splitext(urlparse(target).path)[1].lower()
        if ext in _GP_EXT or "download" in target or "gp_partitura_download" in target:
            content = _read_source(target, binary=True, timeout=15)
            if _looks_like_html_document(content):
                continue
            suffix = _gp_suffix_for_content(content, ext if ext in _GP_EXT else ".gp5")
            path = _save_download(dest_dir, suggested_name, suffix, content, binary=True)
            return Candidate(kind="gp", source_name="web_download", confidence=1.0, path=path, url=target)
    return None


def _download_tab_from_url(url: str, dest_dir: str, suggested_name: str) -> Optional[Candidate]:
    parsed = urlparse(url)
    ext = os.path.splitext(parsed.path)[1].lower()
    text = _read_source(url, timeout=15)
    is_html = _looks_like_html_document(text)
    if (ext in _TAB_EXT and not is_html) or (not is_html and _looks_like_ascii_tab(text)):
        suffix = ext if ext in _TAB_EXT else ".txt"
        path = _save_download(dest_dir, suggested_name, suffix, text, binary=False)
        return Candidate(kind="tab", source_name="web_download", confidence=1.0, path=path, url=url, text=text)

    parser = _HrefParser()
    parser.feed(text)
    hrefs = list(parser.hrefs)
    hrefs.extend(re.findall(r'https?://[^"\'\s>]+\.txt(?:\?[^"\'\s>]*)?', text, flags=re.I))
    hrefs.extend(re.findall(r'["\'](/[^"\']+\.txt(?:\?[^"\']*)?)["\']', text, flags=re.I))
    for href in hrefs:
        target = urljoin(url, href)
        target_ext = os.path.splitext(urlparse(target).path)[1].lower()
        if target_ext not in _TAB_EXT:
            continue
        tab_text = _read_source(target, timeout=15)
        path = _save_download(dest_dir, suggested_name, target_ext, tab_text, binary=False)
        return Candidate(kind="tab", source_name="web_download", confidence=1.0, path=path, url=target, text=tab_text)

    block_parser = _PreTextParser()
    block_parser.feed(text)
    for block in block_parser.blocks:
        if not _looks_like_ascii_tab(block):
            continue
        path = _save_download(dest_dir, suggested_name, ".txt", block + "\n", binary=False)
        return Candidate(kind="tab", source_name="web_download", confidence=1.0, path=path, url=url, text=block)

    visible_text = _html_to_text(text)
    if _looks_like_ascii_tab(visible_text):
        path = _save_download(dest_dir, suggested_name, ".txt", visible_text, binary=False)
        return Candidate(kind="tab", source_name="web_download", confidence=1.0, path=path, url=url, text=visible_text)
    return None


def download_search_result(result: SearchResult, dest_dir: str, *, suggested_name: Optional[str] = None) -> Optional[Candidate]:
    suggested_name = suggested_name or result.title
    try:
        if result.kind == "gp":
            return _download_gp_from_url(result.url, dest_dir, suggested_name)
        if result.kind == "tab":
            return _download_tab_from_url(result.url, dest_dir, suggested_name)
    except Exception as e:
        log.info("download failed for %s (%s)", result.url, e)
        return None
    return None


def _load_catalog(index_url: str):
    payload = _read_source(index_url, timeout=8)
    data = json.loads(payload)
    if isinstance(data, dict):
        items = data.get("items", [])
    elif isinstance(data, list):
        items = data
    else:
        items = []
    return [item for item in items if isinstance(item, dict)]


class _CatalogAdapter(SourceAdapter):
    index_env: str = ""
    score_threshold: float = 0.7
    max_results: int = 3

    def __init__(self, enabled: bool = False, index_url: Optional[str] = None,
                 cache_dir: Optional[str] = None):
        self.enabled = enabled
        self.index_url = index_url or os.getenv(self.index_env)
        base_cache = cache_dir or tempfile.gettempdir()
        self.cache_dir = os.path.join(base_cache, self.name)

    def _catalog_matches(self, song: ResolvedSong):
        if not self.index_url:
            log.info("%s enabled but no catalog configured (%s)", self.name, self.index_env)
            return []
        try:
            items = _load_catalog(self.index_url)
        except Exception as e:
            log.info("%s catalog load failed (%s)", self.name, e)
            return []

        out = []
        for item in items:
            score = score_song_match(song.label, item.get("artist"), item.get("title"))
            if score < self.score_threshold:
                continue
            out.append((score, item))
        out.sort(key=lambda row: row[0], reverse=True)
        return out[:self.max_results]

    def _materialize_file(self, url: str, suggested_name: str) -> Optional[str]:
        os.makedirs(self.cache_dir, exist_ok=True)
        parsed = urlparse(url)
        suffix = os.path.splitext(parsed.path)[1].lower()
        if suffix not in _GP_EXT:
            suffix = ".gp5"
        local_path = os.path.join(self.cache_dir, f"{_slug(suggested_name)}{suffix}")
        if os.path.exists(local_path) and os.path.getsize(local_path) > 0:
            return local_path
        try:
            content = _read_source(url, binary=True, timeout=15)
            with open(local_path, "wb") as handle:
                handle.write(content)
            return local_path
        except Exception as e:
            log.info("%s file download failed (%s)", self.name, e)
            return None


class MusicBrainzResolver:
    """Not a SourceAdapter -- a metadata resolver used by resolve.py.

    Uses the public MusicBrainz API (open, rate-limited, no scraping). Kept here
    so all network code lives together. Falls back gracefully when offline.
    """
    API = "https://musicbrainz.org/ws/2/recording"
    AUTO_ACCEPT_SCORE = 0.72
    SUGGESTION_SCORE = 0.45

    def __init__(self, enabled: bool = True, user_agent: str = "gpforge/0.1 (personal)"):
        self.enabled = enabled
        self.user_agent = user_agent

    def resolve(self, query: str):
        hits = self.search(query)
        if not hits:
            return None
        best = hits[0]
        best_label = format_song_label(best.get("title"), best.get("artist"))
        seen_labels = {best_label}
        alternatives = []
        for hit in hits[1:]:
            if hit["score"] < self.SUGGESTION_SCORE:
                continue
            label = format_song_label(hit.get("title"), hit.get("artist"))
            if label in seen_labels:
                continue
            seen_labels.add(label)
            alternatives.append(label)
        best["alternatives"] = alternatives
        best["accepted"] = best["score"] >= self.AUTO_ACCEPT_SCORE
        return best

    def search(self, query: str, limit: int = 5):
        if not self.enabled:
            return []
        try:
            import requests
        except ImportError:
            log.warning("requests not installed; skipping MusicBrainz")
            return []
        try:
            results = []
            seen_ids = set()
            queries = [{"query": query, "fmt": "json", "limit": limit}]
            artist, title = parse_song_query(query)
            if artist and title:
                queries.append({
                    "query": f'artist:"{artist}" AND recording:"{title}"',
                    "fmt": "json",
                    "limit": limit,
                })
                queries.append({
                    "query": f'recording:"{title}"',
                    "fmt": "json",
                    "limit": limit,
                })

            for params in queries:
                response = requests.get(
                    self.API,
                    params=params,
                    headers={"User-Agent": self.user_agent},
                    timeout=8,
                )
                response.raise_for_status()
                for rec in response.json().get("recordings", []):
                    rec_id = rec.get("id")
                    if rec_id and rec_id in seen_ids:
                        continue
                    if rec_id:
                        seen_ids.add(rec_id)
                    rec_artist = None
                    if rec.get("artist-credit"):
                        rec_artist = rec["artist-credit"][0].get("name")
                    dur = rec.get("length")
                    results.append({
                        "title": rec.get("title", query),
                        "artist": rec_artist,
                        "duration_s": (dur / 1000.0) if dur else None,
                        "mbid": rec_id,
                        "score": score_song_match(query, rec_artist, rec.get("title", query)),
                    })
            return sorted(results, key=lambda rec: rec["score"], reverse=True)[:limit]
        except Exception as e:
            log.info("MusicBrainz lookup failed (%s); using raw query", e)
            return []


class WebSearchDiscovery:
    API = "https://html.duckduckgo.com/html/"

    def __init__(self, enabled: bool = True, user_agent: str = "gpforge/0.1 (search)"):
        self.enabled = enabled
        self.user_agent = user_agent

    def search(self, song: ResolvedSong, *, kinds=("gp", "tab"), limit: int = 5) -> List[SearchResult]:
        if not self.enabled:
            return []
        try:
            import requests
        except ImportError:
            log.warning("requests not installed; skipping web search discovery")
            return []

        query_plan = []
        if "gp" in kinds:
            query_plan.append(("gp", f"{song.label} Guitar Pro GP5"))
        if "tab" in kinds:
            query_plan.append(("tab", f"{song.label} guitar tab"))

        results = []
        seen_urls = set()
        for kind, query in query_plan:
            try:
                response = requests.get(
                    self.API,
                    params={"q": query},
                    headers={"User-Agent": self.user_agent},
                    timeout=8,
                )
                response.raise_for_status()
            except Exception as e:
                log.info("web search failed for %s (%s)", kind, e)
                continue

            parser = _DuckDuckGoResultsParser()
            parser.feed(response.text)
            for row in parser.results:
                url = _decode_duckduckgo_url(row["url"])
                if not url or url in seen_urls:
                    continue
                if not _matches_search_kind(kind, row["title"], url, row["snippet"]):
                    continue
                seen_urls.add(url)
                results.append(SearchResult(
                    title=unescape(row["title"]),
                    url=url,
                    snippet=unescape(row["snippet"] or "") or None,
                    confidence=score_song_match(song.label, song.artist, song.title),
                    kind=kind,
                ))
                if len(results) >= limit:
                    return results
        return results


class OnlineGPAdapter(_CatalogAdapter):
    """Find existing Guitar Pro files via an online catalog/API.

    Plug a permitted source here (e.g. a site with an API, or your own synced
    store). Implement _fetch_candidates to return remote Candidates with
    kind='gp' and a populated .path (after downloading to a temp file) or .url.
    """
    name = "online_gp"
    provides = ("gp",)
    enabled = False
    index_env = "GPFORGE_ONLINE_GP_INDEX_URL"
    score_threshold = 0.75
    max_results = 3

    def search(self, song: ResolvedSong) -> List[Candidate]:
        if not self.enabled:
            log.debug("%s disabled", self.name)
            return []
        return self._fetch_candidates(song)

    def __init__(self, enabled: bool = False, index_url: Optional[str] = None,
                 cache_dir: Optional[str] = None):
        _CatalogAdapter.__init__(self, enabled=enabled, index_url=index_url, cache_dir=cache_dir)

    def _fetch_candidates(self, song: ResolvedSong) -> List[Candidate]:
        out = []
        for score, item in self._catalog_matches(song):
            url = item.get("url")
            if not url:
                continue
            label = format_song_label(item.get("title"), item.get("artist"))
            local_path = self._materialize_file(url, label)
            if not local_path:
                continue
            out.append(Candidate(
                kind="gp",
                source_name=self.name,
                confidence=score,
                path=local_path,
                url=url,
                meta={"provider": "catalog", **item},
            ))
        return out


class OnlineTabAdapter(_CatalogAdapter):
    """Find ASCII tabs online. Same contract; returns kind='tab' with .text."""
    name = "online_tab"
    provides = ("tab",)
    enabled = False
    index_env = "GPFORGE_ONLINE_TAB_INDEX_URL"
    score_threshold = 0.65
    max_results = 3

    def __init__(self, enabled: bool = False, index_url: Optional[str] = None,
                 cache_dir: Optional[str] = None):
        super().__init__(enabled=enabled, index_url=index_url, cache_dir=cache_dir)

    def search(self, song: ResolvedSong) -> List[Candidate]:
        if not self.enabled:
            log.debug("%s disabled", self.name)
            return []
        return self._fetch_candidates(song)

    def _fetch_candidates(self, song: ResolvedSong) -> List[Candidate]:
        out = []
        for score, item in self._catalog_matches(song):
            text = item.get("text")
            url = item.get("url")
            if text is None and url:
                try:
                    text = _read_source(url, timeout=15)
                except Exception as e:
                    log.info("%s tab download failed (%s)", self.name, e)
                    continue
            if not text:
                continue
            out.append(Candidate(
                kind="tab",
                source_name=self.name,
                confidence=score,
                url=url,
                text=text,
                meta={"provider": "catalog", **item},
            ))
        return out


class OnlineAudioAdapter(SourceAdapter):
    """Locate a reference recording you have rights to analyze.

    For personal use, prefer pointing this at audio you already own. Returns
    kind='audio' Candidates with a local .path after acquisition.
    """
    name = "online_audio"
    provides = ("audio",)
    enabled = False
    API = "https://itunes.apple.com/search"

    def __init__(self, enabled: bool = False, cache_dir: Optional[str] = None):
        self.enabled = enabled
        self.cache_dir = cache_dir or os.path.join(tempfile.gettempdir(), "gpforge-audio")

    def search(self, song: ResolvedSong) -> List[Candidate]:
        if not self.enabled:
            log.debug("%s disabled", self.name)
            return []
        return self._fetch_candidates(song)

    def _fetch_candidates(self, song: ResolvedSong) -> List[Candidate]:
        try:
            import requests
        except ImportError:
            log.warning("requests not installed; skipping online audio")
            return []

        try:
            response = requests.get(
                self.API,
                params={
                    "term": song.label,
                    "entity": "song",
                    "media": "music",
                    "limit": 5,
                },
                timeout=8,
            )
            response.raise_for_status()
            results = response.json().get("results", [])
        except Exception as e:
            log.info("online audio lookup failed (%s)", e)
            return []

        out: List[Candidate] = []
        for rec in results:
            preview_url = rec.get("previewUrl")
            if not preview_url:
                continue
            confidence = score_song_match(song.label, rec.get("artistName"), rec.get("trackName"))
            if confidence < 0.65:
                continue
            local_path = self._materialize_preview(requests, preview_url, rec.get("trackId"))
            if not local_path:
                continue
            out.append(Candidate(
                kind="audio",
                source_name=self.name,
                confidence=confidence,
                path=local_path,
                url=preview_url,
                meta={
                    "provider": "itunes_preview",
                    "artist": rec.get("artistName"),
                    "title": rec.get("trackName"),
                },
            ))
        return out

    def _materialize_preview(self, requests_mod, preview_url: str, track_id) -> Optional[str]:
        os.makedirs(self.cache_dir, exist_ok=True)
        parsed = urlparse(preview_url)
        ext = os.path.splitext(parsed.path)[1] or ".m4a"
        safe_id = str(track_id or abs(hash(preview_url)))
        local_path = os.path.join(self.cache_dir, f"{safe_id}{ext}")
        if os.path.exists(local_path) and os.path.getsize(local_path) > 0:
            return local_path
        try:
            response = requests_mod.get(preview_url, timeout=15)
            response.raise_for_status()
            with open(local_path, "wb") as handle:
                handle.write(response.content)
            return local_path
        except Exception as e:
            log.info("preview download failed (%s)", e)
            return None
