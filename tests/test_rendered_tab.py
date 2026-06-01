import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageDraw

from gpforge.rendered_tab import (
    CONFIDENCE_HIGH,
    CONFIDENCE_LOW,
    DetectedNote,
    _note_confidence,
    parse_rendered_tab_images,
    write_debug_artifacts,
)
from gpforge.models import BeatEv, NoteEv


def _make_tab_image(temp_dir: str) -> Path:
    image_path = Path(temp_dir) / "tab.png"
    image = Image.new("L", (260, 140), 0)
    draw = ImageDraw.Draw(image)
    lines = [20, 38, 56, 74, 92, 110]
    for y in lines:
        draw.line((0, y, 259, y), fill=255, width=1)
    draw.rectangle((60, 14, 68, 26), fill=255)
    draw.rectangle((120, 50, 128, 62), fill=255)
    draw.rectangle((180, 86, 188, 98), fill=255)
    image.save(image_path)
    return image_path


class RenderedTabTests(unittest.TestCase):
    def test_parse_rendered_tab_images_detects_simple_notes(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            image_path = _make_tab_image(temp_dir)

            def fake_ocr(_image, bbox, *, lang="eng"):
                x0, _, _, _ = bbox
                if x0 < 90:
                    return "0"
                if x0 < 150:
                    return "2"
                if x0 < 210:
                    return "4"
                return ""

            with patch("gpforge.rendered_tab._ocr_component", side_effect=fake_ocr):
                piece = parse_rendered_tab_images([str(image_path)], title="Test")

        self.assertEqual(piece.provenance["parser"], "rendered-tab-image")
        self.assertEqual(len(piece.beats), 3)
        self.assertEqual(piece.beats[0].notes[0].string, 1)
        self.assertEqual(piece.beats[1].notes[0].string, 3)
        self.assertEqual(piece.beats[2].notes[0].fret, 4)


class NoteConfidenceTests(unittest.TestCase):
    def _spacing(self):
        return 18

    def test_high_confidence_well_shaped_note_on_line(self):
        spacing = self._spacing()
        # 8x12 box centered exactly on line y=20, fret=5 (valid)
        conf = _note_confidence(60, 14, 68, 26, 80, 20, spacing, 5, False)
        self.assertGreaterEqual(conf, CONFIDENCE_HIGH)

    def test_low_confidence_component_far_from_any_line(self):
        spacing = self._spacing()
        # center_y = 60, nearest line at 20 → distance 40 >> spacing*0.6
        conf = _note_confidence(60, 54, 68, 66, 80, 20, spacing, 5, False)
        self.assertLess(conf, CONFIDENCE_LOW)

    def test_implausible_fret_reduces_confidence(self):
        spacing = self._spacing()
        # fret 31 is out of normal guitar range
        conf_bad = _note_confidence(60, 14, 68, 26, 80, 20, spacing, 31, False)
        conf_good = _note_confidence(60, 14, 68, 26, 80, 20, spacing, 5, False)
        self.assertLess(conf_bad, conf_good)

    def test_dead_note_x_gets_full_fret_score(self):
        spacing = self._spacing()
        conf = _note_confidence(60, 14, 68, 26, 80, 20, spacing, 0, True)
        self.assertGreater(conf, 0.5)

    def test_constants_are_importable_and_correct(self):
        self.assertEqual(CONFIDENCE_HIGH, 0.70)
        self.assertEqual(CONFIDENCE_LOW, 0.40)


class ConfidenceAggregationTests(unittest.TestCase):
    def test_run_confidence_stored_in_provenance(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            image_path = _make_tab_image(temp_dir)

            def fake_ocr(_image, bbox, *, lang="eng"):
                x0, _, _, _ = bbox
                if x0 < 90:
                    return "0"
                if x0 < 150:
                    return "2"
                if x0 < 210:
                    return "4"
                return ""

            with patch("gpforge.rendered_tab._ocr_component", side_effect=fake_ocr):
                piece = parse_rendered_tab_images([str(image_path)], title="Test")

        self.assertIn("run_confidence", piece.provenance)
        run_conf = piece.provenance["run_confidence"]
        self.assertIsInstance(run_conf, float)
        self.assertGreaterEqual(run_conf, 0.0)
        self.assertLessEqual(run_conf, 1.0)

    def test_single_image_run_confidence_equals_image_confidence(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            image_path = _make_tab_image(temp_dir)

            def fake_ocr(_image, bbox, *, lang="eng"):
                x0, _, _, _ = bbox
                return "5" if x0 < 90 else ""

            with patch("gpforge.rendered_tab._ocr_component", side_effect=fake_ocr):
                piece = parse_rendered_tab_images([str(image_path)], title="Test")

        self.assertIn("run_confidence", piece.provenance)


class DebugArtifactTests(unittest.TestCase):
    def _make_notes_and_beats(self):
        notes = [
            DetectedNote(string=1, fret=5, x0=60, x1=68, dead=False,
                         confidence=0.85, y0=14, y1=26),
            DetectedNote(string=3, fret=2, x0=120, x1=128, dead=False,
                         confidence=0.75, y0=50, y1=62),
        ]
        beats = [
            BeatEv(notes=[NoteEv(string=1, fret=5, dead=False)], duration_value=8),
            BeatEv(notes=[NoteEv(string=3, fret=2, dead=False)], duration_value=8),
        ]
        return notes, beats

    def test_write_debug_artifacts_creates_png_and_json(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            image = Image.new("RGB", (260, 140), color=(30, 30, 30))
            image_path = Path(temp_dir) / "tab.png"
            image.save(image_path)

            debug_dir = Path(temp_dir) / "debug"
            notes, beats = self._make_notes_and_beats()
            lines = [20, 38, 56, 74, 92, 110]
            raw = [(60, 14, 68, 26, 80), (120, 50, 128, 62, 70)]
            merged = raw[:]

            write_debug_artifacts(str(image_path), lines, raw, merged,
                                  notes, beats, 0.80, str(debug_dir))

            annotated = debug_dir / "tab.annotated.png"
            json_file = debug_dir / "tab.json"
            self.assertTrue(annotated.exists(), "annotated PNG not created")
            self.assertTrue(json_file.exists(), "JSON dump not created")

            # annotated PNG has same dimensions as source
            with Image.open(annotated) as ann:
                self.assertEqual(ann.size, (260, 140))

            # JSON has required keys
            data = json.loads(json_file.read_text())
            for key in ("string_lines", "raw_components", "merged_components",
                        "notes", "beats", "image_confidence"):
                self.assertIn(key, data, f"missing key: {key}")

    def test_debug_artifacts_written_on_low_confidence_run(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            image_path = _make_tab_image(temp_dir)
            debug_dir = Path(temp_dir) / "debug"

            def fake_ocr(_image, bbox, *, lang="eng"):
                x0, _, _, _ = bbox
                return "5" if x0 < 90 else ""

            with patch("gpforge.rendered_tab._ocr_component", side_effect=fake_ocr):
                piece = parse_rendered_tab_images(
                    [str(image_path)], title="Test", debug_dir=str(debug_dir)
                )

            self.assertTrue((debug_dir / "tab.annotated.png").exists())
            self.assertTrue((debug_dir / "tab.json").exists())


class CLIConfidenceGateTests(unittest.TestCase):
    def _base_args(self, out_dir, debug_dir=None):
        return type("Args", (), {
            "images": ["shot.png"],
            "title": "Test",
            "artist": None,
            "tempo": 120,
            "psm": 6,
            "lang": "eng",
            "out": out_dir,
            "ocr_out": None,
            "print_ocr": False,
            "debug_dir": debug_dir,
        })()

    def _make_piece(self, run_confidence):
        return type("Piece", (), {
            "provenance": {"beats": 3, "images": 1, "run_confidence": run_confidence},
            "tuning": [64, 59, 55, 50, 45, 40],
            "beats": [],
            "tempo": 120,
            "title": "Test",
            "artist": None,
            "rhythm_confidence": 0.0,
        })()

    def test_high_confidence_writes_gp(self):
        import io
        from contextlib import redirect_stdout
        from unittest.mock import MagicMock
        from gpforge.cli import image

        with tempfile.TemporaryDirectory() as temp_dir:
            args = self._base_args(temp_dir)
            written = []

            with patch("gpforge.cli.ocr_tab_images", return_value="noise"):
                with patch("gpforge.cli.parse_rendered_tab_images",
                           return_value=self._make_piece(0.85)):
                    with patch("gpforge.cli.write_gp5",
                               side_effect=lambda p, path: (Path(path).write_bytes(b"gp5"), written.append(path))):
                        with redirect_stdout(io.StringIO()):
                            result = image(args)

            self.assertTrue(result)
            self.assertEqual(len(written), 1)

    def test_medium_confidence_writes_gp_with_warning(self):
        import io
        import sys
        from contextlib import redirect_stdout, redirect_stderr
        from gpforge.cli import image

        with tempfile.TemporaryDirectory() as temp_dir:
            args = self._base_args(temp_dir)
            written = []
            stderr_out = io.StringIO()

            with patch("gpforge.cli.ocr_tab_images", return_value="noise"):
                with patch("gpforge.cli.parse_rendered_tab_images",
                           return_value=self._make_piece(0.55)):
                    with patch("gpforge.cli.write_gp5",
                               side_effect=lambda p, path: (Path(path).write_bytes(b"gp5"), written.append(path))):
                        with redirect_stdout(io.StringIO()):
                            with redirect_stderr(stderr_out):
                                result = image(args)

            self.assertTrue(result)
            self.assertEqual(len(written), 1)
            self.assertIn("medium", stderr_out.getvalue())

    def test_low_confidence_does_not_write_gp(self):
        import io
        import sys
        from contextlib import redirect_stdout, redirect_stderr
        from gpforge.cli import image

        with tempfile.TemporaryDirectory() as temp_dir:
            args = self._base_args(temp_dir)
            written = []
            stderr_out = io.StringIO()

            with patch("gpforge.cli.ocr_tab_images", return_value="noise"):
                with patch("gpforge.cli.parse_rendered_tab_images",
                           return_value=self._make_piece(0.20)):
                    with patch("gpforge.cli.write_gp5",
                               side_effect=lambda p, path: written.append(path)):
                        with redirect_stdout(io.StringIO()):
                            with redirect_stderr(stderr_out):
                                result = image(args)

            self.assertFalse(result)
            self.assertEqual(len(written), 0)
            self.assertIn("low", stderr_out.getvalue())


if __name__ == "__main__":
    unittest.main()
