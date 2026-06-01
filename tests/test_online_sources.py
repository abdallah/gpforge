import tempfile
import unittest
import json
from pathlib import Path
from unittest.mock import patch

from gpforge.models import ResolvedSong, SearchResult
from gpforge.resolve import resolve_song
from gpforge.tabparse import parse_tab
from gpforge.sources.online import (MusicBrainzResolver, OnlineAudioAdapter,
                                    OnlineGPAdapter, OnlineTabAdapter,
                                    WebSearchDiscovery, download_search_result)


class FakeResponse:
    def __init__(self, payload, *, content=b""):
        self._payload = payload
        self.content = content
        self.text = payload if isinstance(payload, str) else ""

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


class FakeResolver:
    def resolve(self, query):
        return {
            "title": "Dry County",
            "artist": "Bon Jovi",
            "duration_s": 582.0,
            "mbid": "bon-jovi-dry-county",
            "accepted": True,
            "alternatives": ["The Hands - Dry Country"],
        }


class ResolverTests(unittest.TestCase):
    @patch("requests.get")
    def test_musicbrainz_prefers_correct_song_and_lists_alternatives(self, mock_get):
        def fake_get(url, params=None, headers=None, timeout=None):
            query = (params or {}).get("query", "")
            if query == "bonjovi - dry country":
                return FakeResponse({
                    "recordings": [
                        {
                            "id": "hands",
                            "title": "Dry Country",
                            "artist-credit": [{"name": "The Hands"}],
                            "length": 210000,
                        }
                    ]
                })
            if query == 'artist:"bonjovi" AND recording:"dry country"':
                return FakeResponse({"recordings": []})
            if query == 'recording:"dry country"':
                return FakeResponse({
                    "recordings": [
                        {
                            "id": "bon-jovi",
                            "title": "Dry County",
                            "artist-credit": [{"name": "Bon Jovi"}],
                            "length": 582000,
                        },
                        {
                            "id": "greensky",
                            "title": "Dry Country",
                            "artist-credit": [{"name": "Greensky Bluegrass"}],
                            "length": 190000,
                        },
                    ]
                })
            raise AssertionError(f"unexpected query: {query}")

        mock_get.side_effect = fake_get
        result = MusicBrainzResolver(enabled=True).resolve("bonjovi - dry country")

        self.assertTrue(result["accepted"])
        self.assertEqual(result["title"], "Dry County")
        self.assertEqual(result["artist"], "Bon Jovi")
        self.assertIn("The Hands - Dry Country", result["alternatives"])

    def test_resolve_song_ignores_weak_cached_match(self):
        with tempfile.NamedTemporaryFile(suffix=".db") as handle:
            from gpforge.cache import Cache

            cache = Cache(handle.name)
            cache.put_song("bonjovi - dry country", ResolvedSong(
                title="Golf Bonjovi",
                artist="Julien Dore",
                source="musicbrainz",
            ))

            song = resolve_song("bonjovi - dry country", cache=cache, mb=FakeResolver())
            self.assertEqual(song.label, "Bon Jovi - Dry County")
            self.assertEqual(song.source, "musicbrainz")
            cache.close()


class OnlineAudioAdapterTests(unittest.TestCase):
    @patch("requests.get")
    def test_itunes_preview_search_downloads_audio_candidate(self, mock_get):
        def fake_get(url, params=None, timeout=None):
            if url == OnlineAudioAdapter.API:
                return FakeResponse({
                    "results": [
                        {
                            "trackId": 123,
                            "trackName": "Dry County",
                            "artistName": "Bon Jovi",
                            "previewUrl": "https://audio.example/dry-county.m4a",
                        }
                    ]
                })
            if url == "https://audio.example/dry-county.m4a":
                return FakeResponse({}, content=b"audio-bytes")
            raise AssertionError(f"unexpected url: {url}")

        mock_get.side_effect = fake_get
        with tempfile.TemporaryDirectory() as temp_dir:
            adapter = OnlineAudioAdapter(enabled=True, cache_dir=temp_dir)
            song = ResolvedSong(title="Dry County", artist="Bon Jovi")

            candidates = adapter.search(song)

            self.assertEqual(len(candidates), 1)
            self.assertEqual(candidates[0].kind, "audio")
            self.assertTrue(candidates[0].path.endswith("123.m4a"))


class OnlineCatalogAdapterTests(unittest.TestCase):
    def test_online_gp_catalog_downloads_matching_gp_first(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            temp_path = Path(temp_dir)
            gp_source = temp_path / "dry-county.gp5"
            gp_source.write_bytes(b"gp-binary")
            catalog = temp_path / "gp-index.json"
            catalog.write_text(json.dumps([
                {
                    "artist": "Bon Jovi",
                    "title": "Dry County",
                    "url": f"file://{gp_source}",
                },
                {
                    "artist": "Blackfoot",
                    "title": "Dry Country",
                    "url": f"file://{gp_source}",
                },
            ]), encoding="utf-8")

            adapter = OnlineGPAdapter(enabled=True, index_url=f"file://{catalog}", cache_dir=temp_dir)
            candidates = adapter.search(ResolvedSong(title="Dry County", artist="Bon Jovi"))

            self.assertEqual(len(candidates), 1)
            self.assertEqual(candidates[0].kind, "gp")
            self.assertTrue(Path(candidates[0].path).exists())

    def test_online_tab_catalog_loads_inline_tab_text(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            catalog = Path(temp_dir) / "tab-index.json"
            catalog.write_text(json.dumps({
                "items": [
                    {
                        "artist": "Bon Jovi",
                        "title": "Dry County",
                        "text": "e|----------------|\nB|----------------|\nG|----------------|\nD|------2--4------|\nA|--2-4-----------|\nE|----------------|",
                    }
                ]
            }), encoding="utf-8")

            adapter = OnlineTabAdapter(enabled=True, index_url=f"file://{catalog}")
            candidates = adapter.search(ResolvedSong(title="Dry County", artist="Bon Jovi"))

            self.assertEqual(len(candidates), 1)
            self.assertEqual(candidates[0].kind, "tab")
            self.assertIn("D|------2--4------|", candidates[0].text)


class WebSearchDiscoveryTests(unittest.TestCase):
    @patch("requests.get")
    def test_search_returns_review_links_without_fetching_content(self, mock_get):
        mock_get.return_value = FakeResponse(
            """
            <html><body>
                <a class="result__a" href="https://duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com%2Fbon-jovi-dry-county.gp5">Bon Jovi - Dry County GP5</a>
                <div class="result__snippet">Guitar Pro file</div>
                <a class="result__a" href="https://duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com%2Fdry-county-tab">Bon Jovi Dry County Tab</a>
                <div class="result__snippet">Tab page</div>
            </body></html>
            """
        )
        song = ResolvedSong(title="Dry County", artist="Bon Jovi")

        results = WebSearchDiscovery(enabled=True).search(song, kinds=("gp",), limit=2)

        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].kind, "gp")
        self.assertEqual(results[0].url, "https://example.com/bon-jovi-dry-county.gp5")
        self.assertIn("GP5", results[0].title)


class DownloadSearchResultTests(unittest.TestCase):
    def test_download_direct_gp_file(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            source = Path(temp_dir) / "dry-county.gp5"
            source.write_bytes(b"gp-binary")
            downloaded = download_search_result(
                SearchResult(title="Dry County", url=f"file://{source}", kind="gp"),
                temp_dir,
                suggested_name="Bon Jovi - Dry County",
            )

            self.assertIsNotNone(downloaded)
            self.assertEqual(downloaded.kind, "gp")
            self.assertTrue(Path(downloaded.path).exists())

    def test_download_tab_from_html_pre_block(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            page = Path(temp_dir) / "dry-county.html"
            page.write_text(
                "<html><body><pre>e|----------------|\nB|----------------|\nG|----------------|\nD|------2--4------|\nA|--2-4-----------|\nE|----------------|</pre></body></html>",
                encoding="utf-8",
            )
            downloaded = download_search_result(
                SearchResult(title="Dry County Tab", url=f"file://{page}", kind="tab"),
                temp_dir,
                suggested_name="Bon Jovi - Dry County",
            )

            self.assertIsNotNone(downloaded)
            self.assertEqual(downloaded.kind, "tab")
            self.assertIn("D|------2--4------|", downloaded.text)

    def test_download_gp_from_html_download_link(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            gp = Path(temp_dir) / "dry-county.gp3"
            gp.write_bytes(b"gp-binary")
            page = Path(temp_dir) / "dry-county.html"
            page.write_text(
                f'<html><body><a href="file://{gp}?download">DOWNLOAD</a></body></html>',
                encoding="utf-8",
            )
            downloaded = download_search_result(
                SearchResult(title="Dry County", url=f"file://{page}", kind="gp"),
                temp_dir,
                suggested_name="Bon Jovi - Dry County",
            )

            self.assertIsNotNone(downloaded)
            self.assertEqual(downloaded.kind, "gp")
            self.assertTrue(Path(downloaded.path).exists())

    def test_download_gp_rejects_html_payload(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            fake_gp = Path(temp_dir) / "dry-county.gp5"
            fake_gp.write_text("<!DOCTYPE html><html><body>not a gp file</body></html>", encoding="utf-8")
            downloaded = download_search_result(
                SearchResult(title="Dry County", url=f"file://{fake_gp}", kind="gp"),
                temp_dir,
                suggested_name="Bon Jovi - Dry County",
            )

            self.assertIsNone(downloaded)

    def test_download_gp_download_link_saves_gpx_magic_as_gpx(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            payload = Path(temp_dir) / "payload.bin"
            payload.write_bytes(b"BCFZ\x00\x01fake-gpx")
            page = Path(temp_dir) / "dry-county.html"
            page.write_text(
                f'<html><body><a href="file://{payload}?download">DOWNLOAD</a></body></html>',
                encoding="utf-8",
            )
            downloaded = download_search_result(
                SearchResult(title="Dry County", url=f"file://{page}", kind="gp"),
                temp_dir,
                suggested_name="Bon Jovi - Dry County",
            )

            self.assertIsNotNone(downloaded)
            self.assertTrue(downloaded.path.endswith(".gpx"))

    def test_download_direct_gp_download_url_without_extension(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            payload = Path(temp_dir) / "payload"
            payload.write_bytes(b"BCFZ\x00\x01fake-gpx")
            downloaded = download_search_result(
                SearchResult(title="Dry County", url=f"file://{payload}?download", kind="gp"),
                temp_dir,
                suggested_name="Bon Jovi - Dry County",
            )

            self.assertIsNotNone(downloaded)
            self.assertTrue(downloaded.path.endswith(".gpx"))

    def test_download_tab_from_visible_html_text(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            page = Path(temp_dir) / "dry-county-visible.html"
            page.write_text(
                "<html><body><h1>Dry County</h1><div>e|----------------|</div><div>B|----------------|</div><div>G|----------------|</div><div>D|------2--4------|</div><div>A|--2-4-----------|</div><div>E|----------------|</div></body></html>",
                encoding="utf-8",
            )
            downloaded = download_search_result(
                SearchResult(title="Dry County Tab", url=f"file://{page}", kind="tab"),
                temp_dir,
                suggested_name="Bon Jovi - Dry County",
            )

            self.assertIsNotNone(downloaded)
            self.assertEqual(downloaded.kind, "tab")
            self.assertIn("D|------2--4------|", downloaded.text)


class TabParseNormalizationTests(unittest.TestCase):
    def test_parse_tab_normalizes_html_dash_entities(self):
        text = "\n".join([
            "E|------------------|",
            "B|------------------|",
            "G|------10&#8212;12--|",
            "D|--10h12&#8212;12---|",
            "A|------------------|",
            "E|------------------|",
        ])

        piece = parse_tab(text, title="Dry County")
        max_fret = max(note.fret for beat in piece.beats for note in beat.notes)

        self.assertEqual(max_fret, 12)

    def test_parse_tab_splits_compound_fret_runs(self):
        text = "\n".join([
            "E|--------------------------------15-17-18-20vv-18p17p151818p1717-|",
            "B|--18p17p15---16p15p13-16p15p13/18--------------------------------|",
            "G|------------------------------------------------------------------|",
            "D|------------------------------------------------------------------|",
            "A|------------------------------------------------------------------|",
            "E|------------------------------------------------------------------|",
        ])

        piece = parse_tab(text, title="Dry County")
        max_fret = max(note.fret for beat in piece.beats for note in beat.notes)

        self.assertLessEqual(max_fret, 20)

    def test_download_tab_from_html_txt_link(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            txt = Path(temp_dir) / "dry-county.txt"
            txt.write_text(
                "e|----------------|\nB|----------------|\nG|----------------|\nD|------2--4------|\nA|--2-4-----------|\nE|----------------|\n",
                encoding="utf-8",
            )
            page = Path(temp_dir) / "dry-county-linked.html"
            page.write_text(f'<html><body><a href="file://{txt}">Download</a></body></html>', encoding="utf-8")
            downloaded = download_search_result(
                SearchResult(title="Dry County Tab", url=f"file://{page}", kind="tab"),
                temp_dir,
                suggested_name="Bon Jovi - Dry County",
            )

            self.assertIsNotNone(downloaded)
            self.assertEqual(downloaded.kind, "tab")
            self.assertIn("D|------2--4------|", downloaded.text)


if __name__ == "__main__":
    unittest.main()