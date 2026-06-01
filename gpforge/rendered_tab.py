"""Rendered tablature image parser.

This parser targets screenshot-style tablature where strings are drawn as six
horizontal lines and fret numbers are placed directly on those lines. It does
not try to understand full standard notation; it only recovers string/fret
events well enough to feed the existing GP writer.
"""
from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from statistics import median
from typing import Iterable, List, Sequence, Tuple

from PIL import Image, ImageDraw, ImageOps

from .models import BeatEv, NoteEv, Piece, STANDARD_TUNING

CONFIDENCE_HIGH = 0.70
CONFIDENCE_LOW = 0.40


@dataclass
class DetectedNote:
    string: int
    fret: int
    x0: int
    x1: int
    dead: bool = False
    confidence: float = 1.0
    y0: int = 0
    y1: int = 0


def _cluster_positions(values: Iterable[int], gap: int = 2) -> List[List[int]]:
    values = sorted(values)
    if not values:
        return []
    groups = [[values[0]]]
    for value in values[1:]:
        if value - groups[-1][-1] <= gap:
            groups[-1].append(value)
        else:
            groups.append([value])
    return groups


def _detect_string_lines(binary: List[List[int]]) -> List[int]:
    row_counts = [sum(row) for row in binary]
    threshold = max(30, int(max(row_counts, default=0) * 0.4))
    candidates = [index for index, count in enumerate(row_counts) if count >= threshold]
    groups = _cluster_positions(candidates, gap=2)
    centers = [round(sum(group) / len(group)) for group in groups]
    if len(centers) < 6:
        raise ValueError("could not detect six rendered tab strings")
    if len(centers) == 6:
        return centers

    best = None
    best_score = None
    for start in range(0, len(centers) - 5):
        subset = centers[start:start + 6]
        diffs = [subset[i + 1] - subset[i] for i in range(5)]
        avg = sum(diffs) / len(diffs)
        spread = sum(abs(diff - avg) for diff in diffs)
        score = (spread, -sum(row_counts[row] for row in subset))
        if best_score is None or score < best_score:
            best_score = score
            best = subset
    return best or centers[:6]


def _remove_staff_lines(binary: List[List[int]], lines: Sequence[int], pad: int = 1) -> List[List[int]]:
    stripped = [row[:] for row in binary]
    for line in lines:
        for y in range(max(0, line - pad), min(len(stripped), line + pad + 1)):
            stripped[y] = [0] * len(stripped[y])
    return stripped


def _find_components(binary: List[List[int]]) -> List[Tuple[int, int, int, int, int]]:
    height = len(binary)
    width = len(binary[0]) if height else 0
    visited = [[False] * width for _ in range(height)]
    components = []

    for y in range(height):
        for x in range(width):
            if not binary[y][x] or visited[y][x]:
                continue
            stack = [(x, y)]
            visited[y][x] = True
            min_x = max_x = x
            min_y = max_y = y
            area = 0
            while stack:
                cx, cy = stack.pop()
                area += 1
                min_x = min(min_x, cx)
                max_x = max(max_x, cx)
                min_y = min(min_y, cy)
                max_y = max(max_y, cy)
                for ny in range(max(0, cy - 1), min(height, cy + 2)):
                    for nx in range(max(0, cx - 1), min(width, cx + 2)):
                        if visited[ny][nx] or not binary[ny][nx]:
                            continue
                        visited[ny][nx] = True
                        stack.append((nx, ny))
            components.append((min_x, min_y, max_x, max_y, area))
    return components


def _horizontal_overlap(a: Tuple[int, int], b: Tuple[int, int]) -> int:
    return max(0, min(a[1], b[1]) - max(a[0], b[0]) + 1)


def _merge_split_components(components: List[Tuple[int, int, int, int, int]], spacing: int):
    merged = sorted(components, key=lambda item: (item[0], item[1]))
    changed = True
    while changed:
        changed = False
        next_components = []
        used = [False] * len(merged)
        for index, component in enumerate(merged):
            if used[index]:
                continue
            x0, y0, x1, y1, area = component
            for other_index in range(index + 1, len(merged)):
                if used[other_index]:
                    continue
                ox0, oy0, ox1, oy1, oarea = merged[other_index]
                overlap = _horizontal_overlap((x0, x1), (ox0, ox1))
                min_width = min(x1 - x0 + 1, ox1 - ox0 + 1)
                vertical_gap = max(oy0 - y1, y0 - oy1)
                if overlap < max(2, int(min_width * 0.6)):
                    continue
                if vertical_gap > max(8, int(spacing * 0.45)):
                    continue
                x0 = min(x0, ox0)
                y0 = min(y0, oy0)
                x1 = max(x1, ox1)
                y1 = max(y1, oy1)
                area += oarea
                used[other_index] = True
                changed = True
            used[index] = True
            next_components.append((x0, y0, x1, y1, area))
        merged = sorted(next_components, key=lambda item: (item[0], item[1]))
    return merged


def _normalize_digit_text(text: str) -> str:
    raw = text.strip()
    if not raw:
        return ""
    mapped = []
    for char in raw:
        if char in "xX":
            mapped.append("x")
        elif char.isdigit():
            mapped.append(char)
        elif char in "OoD":
            mapped.append("0")
        elif char in "Ss":
            mapped.append("5")
        elif char in "Zz":
            mapped.append("2")
        elif char in "IiLl|!":
            mapped.append("1")
    return "".join(mapped)


def _note_confidence(x0: int, y0: int, x1: int, y1: int, area: int,
                     nearest_line_y: int, spacing: int, fret: int, dead: bool) -> float:
    box_w = x1 - x0 + 1
    box_h = y1 - y0 + 1
    center_y = (y0 + y1) / 2.0

    aspect = box_w / max(1, box_h)
    shape_ok = 0.3 <= aspect <= 2.5 if dead else 0.3 <= aspect <= 2.0
    shape_score = 1.0 if shape_ok else 0.5

    expected_area = max(1, spacing * spacing * 0.08)
    area_score = min(1.0, area / expected_area)

    if dead:
        fret_score = 1.0
    elif 0 <= fret <= 24:
        fret_score = 1.0
    elif fret <= 30:
        fret_score = 0.5
    else:
        fret_score = 0.2

    # proximity is multiplicative: a component far from any string line suppresses the total
    dist = abs(center_y - nearest_line_y)
    prox_mult = max(0.0, 1.0 - dist / max(1.0, spacing * 0.6))
    base = shape_score * 0.35 + area_score * 0.30 + fret_score * 0.35
    return base * (0.3 + 0.7 * prox_mult)


def _ocr_component(gray: Image.Image, bbox: Tuple[int, int, int, int], *, lang: str = "eng") -> str:
    tesseract = shutil.which("tesseract")
    if not tesseract:
        raise RuntimeError("tesseract is required for rendered tab screenshots; install it first.")

    x0, y0, x1, y1 = bbox
    crop = gray.crop((max(0, x0 - 2), max(0, y0 - 2), x1 + 3, y1 + 3))
    crop = ImageOps.autocontrast(crop)
    crop = crop.point(lambda value: 255 if value >= 160 else 0)
    crop = crop.resize((crop.width * 4, crop.height * 4))
    psm = "7" if crop.width > crop.height * 1.25 else "10"

    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as handle:
        tmp = Path(handle.name)
    try:
        crop.save(tmp)
        proc = subprocess.run(
            [
                tesseract,
                str(tmp),
                "stdout",
                "--psm",
                psm,
                "-l",
                lang,
                "-c",
                "tessedit_char_whitelist=0123456789xXOoSsZzIiLl|!",
            ],
            capture_output=True,
            text=True,
            check=True,
        )
    finally:
        tmp.unlink(missing_ok=True)
    return _normalize_digit_text(proc.stdout)


def _group_notes(notes: Sequence[DetectedNote], spacing: int) -> List[BeatEv]:
    if not notes:
        return []
    tolerance = max(8, int(spacing * 0.65))
    beats: List[BeatEv] = []
    current: List[DetectedNote] = []
    anchor = None
    for note in sorted(notes, key=lambda item: (item.x0, item.string)):
        if not current:
            current = [note]
            anchor = note.x0
            continue
        if note.x0 - anchor <= tolerance:
            current.append(note)
            continue
        beats.append(
            BeatEv(
                notes=[NoteEv(string=item.string, fret=item.fret, dead=item.dead) for item in sorted(current, key=lambda value: value.string)],
                duration_value=8,
            )
        )
        current = [note]
        anchor = note.x0
    if current:
        beats.append(
            BeatEv(
                notes=[NoteEv(string=item.string, fret=item.fret, dead=item.dead) for item in sorted(current, key=lambda value: value.string)],
                duration_value=8,
            )
        )
    return beats


def _extract_image_notes(
    image_path: str, *, lang: str = "eng"
) -> Tuple[List[DetectedNote], int, List[int], List[Tuple[int, int, int, int, int]], List[Tuple[int, int, int, int, int]]]:
    image = Image.open(image_path).convert("L")
    image = ImageOps.autocontrast(image)
    width, height = image.size
    pixels = image.load()
    line_binary = [[1 if pixels[x, y] >= 120 else 0 for x in range(width)] for y in range(height)]
    glyph_binary = [[1 if pixels[x, y] >= 180 else 0 for x in range(width)] for y in range(height)]

    lines = _detect_string_lines(line_binary)
    spacing = int(round(median([lines[index + 1] - lines[index] for index in range(5)])))
    stripped = _remove_staff_lines(glyph_binary, lines, pad=max(1, spacing // 10))
    raw_components = _find_components(stripped)
    merged_components = _merge_split_components(raw_components, spacing)

    notes: List[DetectedNote] = []
    for x0, y0, x1, y1, area in merged_components:
        box_width = x1 - x0 + 1
        box_height = y1 - y0 + 1
        if area < 8:
            continue
        if box_width <= max(4, int(spacing * 0.14)) and box_height >= int(spacing * 0.6):
            continue
        if box_height > spacing * 2.4 and box_width < spacing * 0.9:
            continue
        if box_height > spacing * 3.0:
            continue
        center_y = (y0 + y1) / 2
        nearest = min(range(6), key=lambda index: abs(center_y - lines[index]))
        if abs(center_y - lines[nearest]) > spacing * 0.75:
            continue
        text = _ocr_component(image, (x0, y0, x1, y1), lang=lang)
        if not text:
            continue
        dead = text.lower() == "x"
        if dead:
            fret = 0
        elif not re.fullmatch(r"\d+", text):
            continue
        else:
            fret = int(text)
        conf = _note_confidence(x0, y0, x1, y1, area, lines[nearest], spacing, fret, dead)
        notes.append(DetectedNote(string=nearest + 1, fret=fret, x0=x0, x1=x1, dead=dead,
                                  confidence=conf, y0=y0, y1=y1))
    if not notes:
        raise ValueError(f"no note digits detected in rendered tab image: {image_path}")
    return notes, spacing, lines, raw_components, merged_components


def write_debug_artifacts(
    image_path: str,
    lines: List[int],
    raw_components: List[Tuple[int, int, int, int, int]],
    merged_components: List[Tuple[int, int, int, int, int]],
    notes: List[DetectedNote],
    beats: List[BeatEv],
    image_confidence: float,
    debug_dir: str,
) -> None:
    import json
    from pathlib import Path as _Path

    debug_path = _Path(debug_dir)
    debug_path.mkdir(parents=True, exist_ok=True)
    stem = _Path(image_path).stem

    src = Image.open(image_path).convert("RGB")
    draw = ImageDraw.Draw(src)

    for y in lines:
        draw.line((0, y, src.width - 1, y), fill=(0, 128, 255), width=2)

    for x0, y0, x1, y1, _ in raw_components:
        draw.rectangle((x0, y0, x1, y1), outline=(200, 200, 0))

    for x0, y0, x1, y1, _ in merged_components:
        draw.rectangle((x0, y0, x1, y1), outline=(255, 128, 0))

    for note in notes:
        label = "x" if note.dead else str(note.fret)
        draw.rectangle((note.x0, note.y0, note.x1, note.y1), outline=(0, 255, 0), width=2)
        draw.text((note.x0, max(0, note.y0 - 10)), label, fill=(0, 255, 0))

    beat_anchors = []
    for beat in beats:
        if beat.notes:
            for note in notes:
                if note.string == beat.notes[0].string and note.fret == beat.notes[0].fret:
                    beat_anchors.append(note.x0)
                    break

    for ax in beat_anchors:
        draw.line((ax, 0, ax, src.height - 1), fill=(255, 0, 255), width=1)

    src.save(debug_path / f"{stem}.annotated.png")

    beats_data = []
    for beat in beats:
        beats_data.append([{"string": n.string, "fret": n.fret, "dead": n.dead} for n in beat.notes])

    dump = {
        "string_lines": lines,
        "raw_components": [list(c) for c in raw_components],
        "merged_components": [list(c) for c in merged_components],
        "notes": [
            {"string": n.string, "fret": n.fret, "x0": n.x0, "x1": n.x1,
             "dead": n.dead, "confidence": round(n.confidence, 4)}
            for n in notes
        ],
        "beats": beats_data,
        "image_confidence": round(image_confidence, 4),
    }
    (debug_path / f"{stem}.json").write_text(
        json.dumps(dump, indent=2), encoding="utf-8"
    )


def parse_rendered_tab_images(image_paths: Sequence[str], *, title: str = "Untitled",
                              artist: str | None = None, tempo: int = 120,
                              lang: str = "eng", debug_dir: str | None = None) -> Piece:
    beats: List[BeatEv] = []
    image_confidences: List[float] = []
    for image_path in image_paths:
        notes, spacing, lines, raw_components, merged_components = _extract_image_notes(image_path, lang=lang)
        image_beats = _group_notes(notes, spacing)
        image_conf = sum(n.confidence for n in notes) / len(notes) if notes else 0.0
        image_confidences.append(image_conf)
        if debug_dir is not None:
            write_debug_artifacts(image_path, lines, raw_components, merged_components,
                                  notes, image_beats, image_conf, debug_dir)
        beats.extend(image_beats)
    if not beats:
        raise ValueError("no rendered tab notes detected")
    run_confidence = sum(image_confidences) / len(image_confidences) if image_confidences else 0.0
    return Piece(
        title=title,
        artist=artist,
        tempo=tempo,
        tuning=list(STANDARD_TUNING),
        beats=beats,
        rhythm_confidence=0.0,
        provenance={
            "parser": "rendered-tab-image",
            "images": len(image_paths),
            "beats": len(beats),
            "run_confidence": round(run_confidence, 4),
        },
    )