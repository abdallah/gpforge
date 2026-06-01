import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from gpforge.ocr import normalize_ocr_text, ocr_tab_images


class OCRTests(unittest.TestCase):
    def test_normalize_ocr_text_fixes_bars_and_dashes(self):
        raw = "E I ————————\nB │ --0-1-3--\n"
        text = normalize_ocr_text(raw)

        self.assertIn("E|--------", text)
        self.assertIn("B|--0-1-3--", text)

    def test_ocr_tab_images_runs_tesseract(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            image = Path(temp_dir) / "shot.png"
            image.write_bytes(b"png")
            completed = subprocess.CompletedProcess(
                args=["tesseract"],
                returncode=0,
                stdout="E|----------------|\nB|----------------|\nG|----------------|\nD|------2--4------|\nA|--2-4-----------|\nE|----------------|\n",
                stderr="",
            )
            with patch("gpforge.ocr.shutil.which", return_value="/usr/bin/tesseract"):
                with patch("gpforge.ocr.subprocess.run", return_value=completed) as run:
                    text = ocr_tab_images([str(image)])

            self.assertIn("D|------2--4------|", text)
            run.assert_called_once()


if __name__ == "__main__":
    unittest.main()