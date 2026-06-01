import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from gpforge.cli import download, download_url, image


class DirectUrlDownloadTests(unittest.TestCase):
    def test_download_url_tries_gp_first_for_all(self):
        saved = []

        def fake_download(result, library, *, suggested_name=None):
            saved.append((result.kind, result.url, suggested_name))
            if result.kind != "gp":
                return None
            target = Path(library) / "la-gitane.gpx"
            target.write_bytes(b"gpx")
            return type("Downloaded", (), {"kind": "gp", "path": str(target)})()

        with tempfile.TemporaryDirectory() as temp_dir:
            with patch("gpforge.cli.download_search_result", side_effect=fake_download):
                result = download_url(
                    "https://gprotab.net/en/tabs/debarre-angelo/la-gitane?download",
                    temp_dir,
                )

        self.assertIsNotNone(result)
        self.assertEqual(saved[0][0], "gp")
        self.assertIn("la gitane", saved[0][2])

    def test_download_command_bypasses_search_for_direct_url(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            target = Path(temp_dir) / "la-gitane.gpx"

            def fake_download(result, library, *, suggested_name=None):
                target.write_bytes(b"gpx")
                return type("Downloaded", (), {"kind": "gp", "path": str(target)})()

            args = type(
                "Args",
                (),
                {
                    "query": "https://gprotab.net/en/tabs/debarre-angelo/la-gitane?download",
                    "library": temp_dir,
                    "kind": "all",
                    "online": False,
                    "limit": 5,
                    "result_index": 1,
                },
            )()

            output = io.StringIO()
            with redirect_stdout(output):
                with patch("gpforge.cli.download_search_result", side_effect=fake_download):
                    with patch("gpforge.cli.resolve_song") as resolve_song:
                        with patch("gpforge.cli.WebSearchDiscovery.search") as search:
                            ok = download(args)

            self.assertTrue(ok)
            resolve_song.assert_not_called()
            search.assert_not_called()
            self.assertIn("saved gp", output.getvalue())


class ImageImportTests(unittest.TestCase):
    def test_image_command_builds_gp_from_ocr_text(self):
        args = type(
            "Args",
            (),
            {
                "images": ["shot-1.png"],
                "title": "La Gitane",
                "artist": "Angelo Debarre",
                "tempo": 120,
                "psm": 6,
                "lang": "eng",
                "out": None,
                "ocr_out": None,
                "print_ocr": False,
            },
        )()

        with tempfile.TemporaryDirectory() as temp_dir:
            args.out = temp_dir
            output = io.StringIO()
            sample_tab = "\n".join([
                "E|----------------|",
                "B|----------------|",
                "G|----------------|",
                "D|------2--4------|",
                "A|--2-4-----------|",
                "E|----------------|",
            ])

            with redirect_stdout(output):
                with patch("gpforge.cli.ocr_tab_images", return_value=sample_tab):
                    out_path = image(args)

            self.assertTrue(out_path)
            self.assertTrue(Path(out_path).exists())
            self.assertIn("built GP from OCR tab", output.getvalue())

    def test_image_command_falls_back_to_rendered_tab_parser(self):
        args = type(
            "Args",
            (),
            {
                "images": ["shot-1.png"],
                "title": "La Gitane",
                "artist": "Angelo Debarre",
                "tempo": 120,
                "psm": 6,
                "lang": "eng",
                "out": None,
                "ocr_out": None,
                "print_ocr": False,
            },
        )()

        with tempfile.TemporaryDirectory() as temp_dir:
            args.out = temp_dir
            output = io.StringIO()
            with redirect_stdout(output):
                with patch("gpforge.cli.ocr_tab_images", return_value="noise"):
                    with patch("gpforge.cli.parse_rendered_tab_images") as rendered:
                        rendered.return_value = type(
                            "Piece",
                            (),
                            {
                                "provenance": {"beats": 3, "images": 1},
                                "tuning": [64, 59, 55, 50, 45, 40],
                                "beats": [],
                                "tempo": 120,
                                "title": "La Gitane",
                                "artist": "Angelo Debarre",
                                "rhythm_confidence": 0.0,
                            },
                        )()
                        with patch("gpforge.cli.write_gp5", side_effect=lambda piece, path: Path(path).write_bytes(b"gp5") or path):
                            out_path = image(args)

            self.assertTrue(out_path)
            self.assertTrue(Path(out_path).exists())
            self.assertIn("trying rendered tab parsing", output.getvalue())


if __name__ == "__main__":
    unittest.main()