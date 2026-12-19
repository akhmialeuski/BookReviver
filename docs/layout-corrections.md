# Correcting part of a page in Layout

Run **Page regions**, select a detected block and choose **Pin block** before changing its
classification or dragging its handles. The pinned list holds only the corrections. Blue dashed
frames show the other results from Heron. Use a blue numbered plus or **Pin another block**
to keep another region. The plus in the toolbar creates a new text block.

Run Layout again after changing the detector settings. Heron refreshes unpinned regions and
XY-cut recomputes reading order across the entire page. The original detection and the corrected
rectangle both take precedence over matching detections. Matching uses the configured intersection
over union threshold. Exact matches always yield to hand edits. If the model splits or joins
paragraphs differently, inspect the result for duplicates.

**Release block for automatic detection** returns the selected area to the model. Releasing
the last pin restores automatic reading order and keeps the picture zones you drew.

To set a specific reading order, edit the automatic list directly without pinning. The arrows
then move blocks within the complete saved list. Existing manual lists, including deliberately
empty ones, retain their order. A page with a fixed list skips model detection.

A corrected picture participates in artwork protection. A block labelled **Page number** is
treated as print by Background and Cleanup when keeping printed marginalia is enabled.
