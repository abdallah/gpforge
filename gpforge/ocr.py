"""OCR helpers for turning screenshot text into ASCII tablature.

This module is intentionally small: it shells out to the `tesseract` CLI when
available, normalizes a few OCR artifacts that commonly appear in monospaced tab
screenshots, and returns plain text for the existing ASCII-tab parser.
"""
from __future__ import annotations

import html
import shutil
import subprocess
from pathlib import Path
import re


_BAR_CHARS = {
    "│": "|",
    "¦": "|",
    "｜": "|",
    "ǀ": "|",
}


def normalize_ocr_text(text: str) -> str:
    text = html.unescape(text).replace("\xa0", " ")
    for old, new in _BAR_CHARS.items():
        text = text.replace(old, new)
    for dash in ("\u2014", "\u2013", "\u2212"):
        text = text.replace(dash, "-")

    lines = []
    for line in text.splitlines():
        cleaned = line.rstrip()
        cleaned = re.sub(r"^([eEbBgGdDaA])\s*[Il!|]\s*", r"\1|", cleaned)
        lines.append(cleaned)
    return "\n".join(lines).strip() + "\n"


def ocr_tab_images(image_paths, *, psm: int = 6, lang: str = "eng") -> str:
    tesseract = shutil.which("tesseract")
    if not tesseract:
        raise RuntimeError("tesseract is required for screenshot OCR; install it first.")

    chunks = []
    for image_path in image_paths:
        if not Path(image_path).exists():
            raise FileNotFoundError(image_path)
        proc = subprocess.run(
            [tesseract, image_path, "stdout", "--psm", str(psm), "-l", lang],
            capture_output=True,
            text=True,
            check=True,
        )
        normalized = normalize_ocr_text(proc.stdout)
        if normalized.strip():
            chunks.append(normalized.strip())

    if not chunks:
        raise ValueError("OCR produced no text.")
    return "\n\n".join(chunks) + "\n"