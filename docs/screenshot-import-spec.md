# Screenshot Import Feature Spec

## Purpose

Define the product, UX, architecture, parsing strategy, confidence model, and validation plan for importing guitar tab screenshots into `gpforge` and exporting a Guitar Pro file.

This spec covers two related but distinct input modes:

1. ASCII tab screenshots, where the screenshot contains text that resembles lines such as `E|---0---|`.
2. Rendered tab screenshots, where the screenshot contains a graphical six-line tab staff with fret numbers drawn on the staff.

The feature goal is not generic music transcription. The goal is a practical path from screenshot-based tab content to a usable `.gp5` output inside the existing `gpforge` pipeline.

## Problem Statement

Users often find usable tabs only inside YouTube videos, TikTok clips, or social posts. In those cases there may be:

1. No downloadable Guitar Pro file.
2. No plain text tab page.
3. Only screenshots captured by the user.

The existing `gpforge` pipeline works well when given:

1. A real GP file.
2. A plain text tab.
3. Search results that can be downloaded as one of the above.

It does not natively solve the case where the source of truth is a screenshot. This feature fills that gap.

## Goals

1. Accept one or more screenshot image files as input.
2. Extract note events from those screenshots.
3. Build a `Piece` that can be written to `.gp5` using the existing GP writer.
4. Reuse as much of the existing pipeline as possible.
5. Preserve a debuggable trail of what the parser extracted.
6. Fail clearly when confidence is too low instead of silently producing nonsense.

## Non-Goals

1. Full optical music recognition for standard notation.
2. Generic video transcription from arbitrary frames.
3. Audio-based pitch detection from the video soundtrack.
4. Automatic recovery of exact rhythm from screenshots alone.
5. Support for every possible tab rendering style in the first version.

## User Stories

1. As a user, I want to pass one or more screenshots and get a `.gp5` file.
2. As a user, I want the tool to save the OCR text when the screenshot contains ASCII tab.
3. As a user, I want a rendered tab screenshot to be parsed even if OCR text extraction fails.
4. As a user, I want the tool to tell me when it is unsure instead of producing junk without warning.
5. As a developer, I want debug artifacts so I can inspect where the parser made mistakes.

## Supported Inputs

### ASCII Tab Screenshots

Characteristics:

1. Monospaced or near-monospaced text.
2. Six textual lines representing strings.
3. Characters such as digits, dashes, `x`, `/`, `\`, `h`, `p`, `b`, `~`.

Current strategy:

1. OCR the screenshot with `tesseract`.
2. Normalize OCR artifacts.
3. Feed the normalized text into `parse_tab()`.

### Rendered Tab Screenshots

Characteristics:

1. Six horizontal graphical string lines.
2. Fret numbers drawn visually on those lines.
3. Often cropped from video or social content.

Current strategy:

1. Detect six string lines from the raster image.
2. Remove the string lines from the binary image.
3. Find connected components for note glyphs.
4. Merge components split by line removal.
5. OCR the isolated digit glyphs.
6. Group note detections horizontally into beats.
7. Build a `Piece` directly from those events.

## Command-Line Contract

### Primary Command

```bash
gpforge image <image1> [<image2> ...] \
  --title "Song Title" \
  --artist "Artist" \
  --tempo 120 \
  --out output \
  --ocr-out output/extracted.txt \
  --print-ocr
```

### Required Inputs

1. One or more image paths.

### Optional Inputs

1. `--title`: Title metadata for the generated GP file.
2. `--artist`: Artist metadata for the generated GP file.
3. `--tempo`: Placeholder tempo when no audio refinement is applied.
4. `--out`: Output directory for `.gp5`.
5. `--ocr-out`: Save extracted OCR text to a file.
6. `--print-ocr`: Print extracted OCR text to stdout.
7. `--psm`: Tesseract page segmentation mode for ASCII OCR path.
8. `--lang`: Tesseract language for OCR.

### Current Fallback Order

1. OCR screenshot(s) as ASCII tab text.
2. If `parse_tab()` rejects the OCR text, attempt rendered tab parsing.
3. If rendered tab parsing fails, return a clear error.

## Output Contract

### Required Outputs

1. A `.gp5` file written to the chosen output directory.
2. Console logs describing which parser path was used.

### Optional Outputs

1. OCR text dump.
2. Future: debug overlays and structured detection dumps.

## Architecture

### Modules

1. `gpforge/cli.py`
   Responsible for command orchestration and parser fallback behavior.
2. `gpforge/ocr.py`
   Responsible for ASCII screenshot OCR and OCR normalization.
3. `gpforge/rendered_tab.py`
   Responsible for rendered tab image parsing.
4. `gpforge/tabparse.py`
   Responsible for converting ASCII tab text into `Piece`.
5. `gpforge/gpwrite.py`
   Responsible for writing `Piece` into `.gp5`.

### Data Flow

#### ASCII Path

```text
images -> OCR -> normalized text -> parse_tab() -> Piece -> write_gp5()
```

#### Rendered Tab Path

```text
images -> line detection -> component extraction -> glyph OCR -> note grouping -> Piece -> write_gp5()
```

## Functional Requirements

### FR-1: Image Ingestion

The system shall accept one or more local image files in formats supported by Pillow.

### FR-2: ASCII OCR Mode

The system shall attempt OCR text extraction first and reuse the existing ASCII tab parser when the OCR output resembles textual tab lines.

### FR-3: Rendered Tab Fallback

If ASCII OCR does not produce recognizable tab lines, the system shall attempt rendered tab parsing.

### FR-4: Six-String Detection

The rendered tab parser shall detect the six string lines of a tab staff from the image raster.

### FR-5: Note Glyph Extraction

The rendered tab parser shall isolate connected components likely to represent fret numbers or muted-note glyphs.

### FR-6: Split Glyph Merging

The rendered tab parser shall merge vertically split glyph fragments when they overlap horizontally and likely belong to one note glyph.

### FR-7: Artifact Rejection

The rendered tab parser shall reject obvious vertical bar or stem artifacts that are too narrow to be fret digits.

### FR-8: Fret Recognition

The rendered tab parser shall convert note glyphs into fret numbers or muted-note markers.

### FR-9: Beat Grouping

The rendered tab parser shall group detections that align horizontally into one beat event.

### FR-10: GP Export

The final parsed `Piece` shall be exported to `.gp5` using the existing writer.

## Non-Functional Requirements

### NFR-1: Debuggability

The feature must expose enough intermediate artifacts that parser failures can be diagnosed on real screenshots.

Minimum acceptable debug surfaces:

1. OCR text dump.
2. Console logs describing which path was used.

Target debug surfaces:

1. Detected string lines.
2. Note bounding boxes.
3. Per-note recognized fret values.
4. Grouped beat positions.

### NFR-2: Safety

The parser should prefer explicit failure over silently producing low-confidence garbage.

### NFR-3: Determinism

Given the same images and same OCR runtime, the output should be stable.

### NFR-4: Local Operation

The screenshot import path should run fully offline after local dependencies are installed.

## Current Limitations

1. Rhythm is still placeholder rhythm unless later refined with audio.
2. Glyph OCR still depends on Tesseract for digit recognition.
3. The rendered parser is tailored to six-line tablature, not standard notation.
4. Multi-digit fret recognition is still heuristic.
5. Overlapping decorations, thick stems, logos, or watermarks can still cause false positives.

## Confidence Model

### Current State

The current implementation has no explicit parse confidence score. It always exports when a `Piece` can be assembled.

### Required Next Step

Add image-parse confidence at three levels:

1. Per-note confidence.
2. Per-image confidence.
3. Whole-run confidence.

### Suggested Confidence Signals

1. OCR certainty or OCR ambiguity count.
2. Component shape plausibility.
3. Horizontal alignment consistency.
4. Fret-range plausibility.
5. Repeated-pattern consistency across neighboring images.
6. Duplicate or conflicting detections at the same x-position.

### Confidence Gate Behavior

1. If confidence is high, export normally.
2. If confidence is medium, export plus strong warning and debug artifacts.
3. If confidence is low, fail closed and request review instead of writing GP.

## Debug Overlay Spec

This is the most important next enhancement for maintainability.

### Proposed Outputs

For each input image, emit a debug PNG showing:

1. Detected string lines.
2. Connected-component bounding boxes.
3. Merged glyph boxes.
4. Recognized fret labels.
5. Beat grouping columns.

### Proposed CLI Flag

```bash
gpforge image shots/*.png --debug-dir output/debug
```

### Proposed Files

1. `output/debug/<image-name>.annotated.png`
2. `output/debug/<image-name>.json`

The JSON should contain:

1. Detected line y-coordinates.
2. Raw components.
3. Merged components.
4. Final note detections.
5. Grouped beat assignments.
6. Confidence values.

## Recommended Future Improvements

### Priority 1: Debug Overlay Export

Reason:

1. Fastest way to inspect parser mistakes on real screenshots.
2. Enables human verification and targeted fixes.

### Priority 2: Replace Tesseract Digit OCR for Rendered Notes

Reason:

1. The rendered parser currently succeeds or fails mostly on glyph OCR quality.
2. A small template matcher or classifier for digits `0-9` and `x` would be more stable than generic OCR.

### Priority 3: Add Parse Confidence and Fail Closed

Reason:

1. Prevents the system from silently writing obviously bad GP files.
2. Creates a clear review workflow.

### Priority 4: Add Image Preprocessing

Suggested preprocessing:

1. Crop to tab region.
2. Normalize contrast.
3. Adaptive thresholding.
4. Optional deskew.

### Priority 5: Sequence-Aware Multi-Image Alignment

Because screenshots are sequential, the parser should eventually:

1. Align overlapping content between adjacent images.
2. Prefer repeated detections across neighboring images.
3. Use continuity to disambiguate uncertain glyphs.

## Validation Plan

### Unit Tests

1. OCR normalization tests.
2. Rendered tab line-detection tests.
3. Connected-component merge tests.
4. Glyph OCR wrapper tests.
5. CLI fallback behavior tests.

### Regression Tests

Maintain a corpus of real screenshot sets with expected note sequences.

For each corpus item, validate:

1. Image parse completes.
2. Generated `Piece` has expected number of beats.
3. Key note sequence fragments match expected values.

### Manual Validation

For every new screenshot set:

1. Generate OCR dump.
2. Generate debug overlays.
3. Open the resulting GP in a GP viewer.
4. Compare against the screenshots.

## Risks

1. Small visual changes in source videos can break heuristic thresholds.
2. Generic OCR is likely to remain noisy on isolated tab glyphs.
3. Without confidence gating, users may trust incorrect exports too early.
4. The rendered parser may overfit to a narrow screenshot style unless backed by a regression corpus.

## Open Questions

1. Should screenshot import write GP immediately, or stage a review file first?
2. Should the rendered parser target only fret digits, or also infer slides, hammers, and other techniques?
3. Should the debug overlay be enabled by default for screenshot imports?
4. Should low-confidence screenshot imports be stored separately from normal outputs?

## Acceptance Criteria

This feature is acceptable when:

1. `gpforge image` can import both ASCII tab screenshots and rendered tab screenshots.
2. The parser writes a structurally valid `.gp5` file.
3. Failures are explicit and debuggable.
4. The repo contains automated tests for both parser paths.
5. The feature is documented in the README and in this spec.

## Current Implementation Status

Implemented:

1. `gpforge image` command.
2. ASCII OCR path.
3. Rendered tab fallback path.
4. Basic line detection, component extraction, split-glyph merging, and beat grouping.
5. Focused tests for OCR, CLI fallback, and rendered-tab parsing.

Not yet implemented:

1. Confidence scoring.
2. Debug overlays.
3. Template-matching or classifier-based digit recognition.
4. Sequence-aware multi-image alignment.
5. Explicit user review workflow for low-confidence runs.