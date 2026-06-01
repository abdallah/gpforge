"""AI vision-based tab parser using Claude's vision API."""
from __future__ import annotations

import base64
import json
import re
from pathlib import Path
from typing import List, Tuple

from .models import BeatEv, NoteEv, Piece, STANDARD_TUNING

_SYSTEM_PROMPT = """\
You are a music transcription assistant that reads guitar tablature from images.

Guitar tab shows strings as horizontal lines with fret numbers on them. The top line
is the highest string (high E = string 1) and the bottom line is the lowest (low E = string 6).
Fret numbers appear on the lines. An "x" or muted marker means the string is not played.

Return ONLY a JSON object — no explanation, no markdown fences:
{
  "strings": 6,
  "beats": [
    {"notes": [{"string": 1, "fret": 7}, {"string": 2, "fret": 5}]},
    {"notes": [{"string": 3, "fret": 0}]}
  ]
}

Rules:
- "strings": total string count (6 for guitar, 4 for bass)
- String numbering: string 1 = top line, string N = bottom line
- For a 4-string bass, set strings=4 and number 1-4; they will be mapped to guitar strings 3-6
- Muted/dead notes: use fret -1
- Technique annotations (h, p, b, /, \\, ~): ignore — just extract the numeric fret
- "8b9" style bends: use the first number (8)
- Read left to right through each row, then move to the next row
- If multiple images are provided they are sequential; read them in order
"""


def _to_base64(path: str) -> Tuple[str, str]:
    suffix = Path(path).suffix.lower()
    media_type = {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".gif": "image/gif",
        ".webp": "image/webp",
    }.get(suffix, "image/png")
    data = base64.standard_b64encode(Path(path).read_bytes()).decode()
    return media_type, data


def parse_tab_images_with_vision(
    image_paths: List[str],
    *,
    title: str = "Untitled",
    artist: str | None = None,
    tempo: int = 120,
    model: str = "claude-opus-4-7",
) -> Piece:
    """Parse guitar tab from images using Claude vision.

    Raises RuntimeError if the anthropic package is not installed.
    Raises ValueError if no valid notes can be extracted.
    """
    try:
        import anthropic
    except ImportError:
        raise RuntimeError(
            "anthropic package is required for --ai mode: pip install anthropic"
        )

    client = anthropic.Anthropic()

    content: list = []
    for path in image_paths:
        media_type, data = _to_base64(path)
        content.append(
            {
                "type": "image",
                "source": {"type": "base64", "media_type": media_type, "data": data},
            }
        )

    instruction = (
        f"These {len(image_paths)} images show guitar tablature in sequence. "
        "Extract ALL notes from ALL images in order."
        if len(image_paths) > 1
        else "Extract all notes from this guitar tab image."
    )
    content.append({"type": "text", "text": instruction})

    response = client.messages.create(
        model=model,
        max_tokens=8192,
        system=_SYSTEM_PROMPT,
        messages=[{"role": "user", "content": content}],
    )

    raw = response.content[0].text.strip()
    match = re.search(r"\{.*\}", raw, re.DOTALL)
    if not match:
        raise ValueError(f"vision model did not return JSON — got: {raw[:300]}")

    parsed = json.loads(match.group())
    num_strings = int(parsed.get("strings", 6))
    beats_raw = parsed.get("beats", [])
    if not beats_raw:
        raise ValueError("vision model returned no beats")

    beats: List[BeatEv] = []
    for beat_obj in beats_raw:
        notes = []
        for note_obj in beat_obj.get("notes", []):
            string = int(note_obj["string"])
            fret = int(note_obj["fret"])
            dead = fret < 0
            if dead:
                fret = 0
            # Map 4-string bass tabs to guitar string numbers 3-6
            if num_strings == 4 and 1 <= string <= 4:
                string += 2
            if not (1 <= string <= 6 and 0 <= fret <= 30):
                continue
            notes.append(NoteEv(string=string, fret=fret, dead=dead))
        if notes:
            beats.append(
                BeatEv(
                    notes=sorted(notes, key=lambda n: n.string),
                    duration_value=8,
                )
            )

    if not beats:
        raise ValueError("no valid notes extracted from vision response")

    return Piece(
        title=title,
        artist=artist,
        tempo=tempo,
        tuning=list(STANDARD_TUNING),
        beats=beats,
        rhythm_confidence=0.0,
        provenance={
            "parser": "vision-ai",
            "model": model,
            "images": len(image_paths),
            "beats": len(beats),
            "run_confidence": 1.0,
        },
    )
