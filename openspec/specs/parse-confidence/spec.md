## Requirements

### Requirement: Per-note confidence scoring
The rendered tab parser SHALL assign a confidence score in [0, 1] to each detected note based on geometric heuristics: component shape plausibility (aspect ratio and area relative to string spacing), distance of the component center from the nearest string line, and fret-range sanity (fret 0–24).

#### Scenario: Well-shaped component near a string line with valid fret
- **WHEN** a detected component has an aspect ratio and area consistent with a single-digit fret number and its center is within 0.3 × spacing of the nearest string line and the recognized fret is in [0, 24]
- **THEN** the note confidence SHALL be >= 0.70

#### Scenario: Component far from any string line
- **WHEN** a detected component's center is more than 0.6 × spacing from the nearest string line
- **THEN** the note confidence SHALL be < 0.40

#### Scenario: Implausible fret value
- **WHEN** the recognized fret value is > 24
- **THEN** the note confidence SHALL be < 0.50

### Requirement: Per-image confidence aggregation
The rendered tab parser SHALL compute a per-image confidence score as the mean of all per-note confidence scores for that image. If no notes are detected the per-image confidence SHALL be 0.0.

#### Scenario: All notes high confidence
- **WHEN** every detected note in an image has confidence >= 0.70
- **THEN** the per-image confidence SHALL be >= 0.70

#### Scenario: Mix of high and low confidence notes
- **WHEN** half of detected notes have confidence 0.80 and half have confidence 0.20
- **THEN** the per-image confidence SHALL be approximately 0.50

### Requirement: Whole-run confidence aggregation
The system SHALL compute a whole-run confidence score as the mean of all per-image confidence scores. If only one image is processed the whole-run confidence equals the per-image confidence.

#### Scenario: Single image run
- **WHEN** one image is processed with per-image confidence 0.65
- **THEN** the whole-run confidence SHALL be 0.65

### Requirement: Confidence gate behavior
The CLI SHALL apply a three-tier gate to the whole-run confidence before writing the GP file.
- HIGH (>= 0.70): export normally, no extra messaging.
- MEDIUM (>= 0.40 and < 0.70): export the GP file AND print a prominent warning to stderr describing the confidence score and recommending review.
- LOW (< 0.40): do NOT write the GP file; print a clear error to stderr and return a non-zero exit code.

#### Scenario: High confidence run
- **WHEN** whole-run confidence is 0.85
- **THEN** `write_gp5` SHALL be called and no confidence warning SHALL be printed

#### Scenario: Medium confidence run
- **WHEN** whole-run confidence is 0.55
- **THEN** `write_gp5` SHALL be called AND a warning SHALL be printed to stderr containing the confidence value

#### Scenario: Low confidence run
- **WHEN** whole-run confidence is 0.25
- **THEN** `write_gp5` SHALL NOT be called and an error message SHALL be printed and the command SHALL return a falsy value

### Requirement: Confidence gate threshold constants
Confidence gate thresholds SHALL be defined as named module-level constants in `gpforge/rendered_tab.py` so they can be tuned without modifying logic.

#### Scenario: Constants are importable
- **WHEN** `from gpforge.rendered_tab import CONFIDENCE_HIGH, CONFIDENCE_LOW` is executed
- **THEN** `CONFIDENCE_HIGH` SHALL equal 0.70 and `CONFIDENCE_LOW` SHALL equal 0.40
