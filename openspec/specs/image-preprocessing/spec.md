## Requirements

### Requirement: Contrast normalization before rendered tab parsing
The rendered tab parser SHALL apply contrast normalization (equivalent to `PIL.ImageOps.autocontrast`) to the grayscale image before constructing the binary pixel grids used for line detection and glyph extraction.

#### Scenario: Low-contrast image is normalized
- **WHEN** an image with a narrow pixel value range is passed to the rendered tab parser
- **THEN** contrast normalization SHALL stretch the range so that string lines and glyph pixels are more clearly separated from the background

#### Scenario: Already-high-contrast image is unchanged in effect
- **WHEN** an image with full pixel value range is passed to the rendered tab parser
- **THEN** contrast normalization SHALL be a no-op and parsing SHALL complete normally

### Requirement: Preprocessing does not change image dimensions
The preprocessing step SHALL NOT alter the width or height of the image. All bounding box coordinates produced by the parser SHALL remain valid with respect to the original image dimensions.

#### Scenario: Image size preserved after preprocessing
- **WHEN** preprocessing is applied to an image of size W × H
- **THEN** the resulting image used for detection SHALL still have size W × H
