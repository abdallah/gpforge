## Requirements

### Requirement: Debug directory CLI flag
The `gpforge image` subcommand SHALL accept an optional `--debug-dir <path>` argument. When provided, debug artifacts SHALL be written to that directory for each input image.

#### Scenario: Flag accepted by CLI
- **WHEN** `gpforge image shot.png --debug-dir output/debug` is executed
- **THEN** the command SHALL not error due to an unrecognized argument

#### Scenario: Flag omitted
- **WHEN** `gpforge image shot.png` is executed without `--debug-dir`
- **THEN** no debug artifacts SHALL be written

### Requirement: Annotated debug PNG per image
For each input image, when `--debug-dir` is provided, the system SHALL write an annotated PNG to `<debug-dir>/<image-stem>.annotated.png`. The annotation SHALL draw:
1. Detected string line positions as colored horizontal lines.
2. Raw connected-component bounding boxes in one color.
3. Merged glyph bounding boxes in a second color.
4. Recognized fret label text above each merged bounding box.
5. Vertical lines or columns marking beat grouping boundaries.

#### Scenario: Annotated PNG is created
- **WHEN** `--debug-dir` is provided and the rendered tab parser successfully detects notes
- **THEN** a file named `<image-stem>.annotated.png` SHALL exist in the debug directory after the run

#### Scenario: Annotated PNG is a valid image
- **WHEN** the annotated PNG is opened with Pillow
- **THEN** it SHALL have the same width and height as the source image

### Requirement: JSON debug dump per image
For each input image, when `--debug-dir` is provided, the system SHALL write a JSON file to `<debug-dir>/<image-stem>.json`. The JSON SHALL contain:
- `string_lines`: list of detected string line y-coordinates.
- `raw_components`: list of `[x0, y0, x1, y1, area]` tuples before merging.
- `merged_components`: list of `[x0, y0, x1, y1, area]` tuples after merging.
- `notes`: list of objects with `string`, `fret`, `x0`, `x1`, `dead`, `confidence`.
- `beats`: list of beat group assignments (each beat: list of note indices).
- `image_confidence`: float.

#### Scenario: JSON is created
- **WHEN** `--debug-dir` is provided and rendered tab parsing succeeds
- **THEN** a file named `<image-stem>.json` SHALL exist in the debug directory

#### Scenario: JSON is valid and contains required keys
- **WHEN** the JSON file is parsed
- **THEN** it SHALL contain keys: `string_lines`, `raw_components`, `merged_components`, `notes`, `beats`, `image_confidence`

### Requirement: Debug artifacts written regardless of confidence tier
The system SHALL write debug artifacts for all confidence tiers (high, medium, low) when `--debug-dir` is provided, including runs where the confidence gate blocks GP export.

#### Scenario: Low confidence run with debug-dir
- **WHEN** whole-run confidence is below the LOW threshold and `--debug-dir` is provided
- **THEN** the annotated PNG and JSON SHALL still be written even though no GP file is written
