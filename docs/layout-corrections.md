# Correcting part of a page in Layout

**Method** chooses what finds the blocks. **Docling Heron** is a neural model that names every kind of
block and is downloaded once. **Classical** is the page layout analysis of Tesseract. It needs no neural
model and tells apart text, footnotes, tables, pictures and rules, so label page headers by hand. Either method
leaves the page numbers to the book, as the last section describes.

Run **Page regions**, select a detected block and choose **Pin block** before changing its
classification or dragging its handles. The pinned list holds only the corrections. Blue dashed
frames show the other blocks the method found. Use a blue numbered plus or **Pin another block**
to keep another region. The plus in the toolbar creates a new text block.

Run Layout again after changing the detector settings. The method refreshes unpinned regions and
XY-cut recomputes reading order across the entire page. A fresh detection yields to a pin in two
cases. When the corrected rectangle holds more than the configured overlap share of the
detection's own area, the detection is dropped, so a pin dragged over a neighbouring block joins
that block for good. When the detection matches the original detection of the pin at the
configured intersection over union threshold, it is dropped too, so a moved block leaves nothing
behind. Exact matches always yield to hand edits. If the method splits or joins paragraphs
differently, inspect the result for duplicates.

**Release block for automatic detection** returns the selected area to the method. Releasing
the last pin restores automatic reading order and keeps the picture zones you drew.

To set a specific reading order, edit the automatic list directly without pinning. The arrows
then move blocks within the complete saved list. Existing manual lists, including deliberately
empty ones, retain their order. A page with a fixed list skips automatic detection.

A corrected picture participates in artwork protection. A block labelled **Page number** is
treated as print by Background and Cleanup when keeping printed marginalia is enabled.
Recognition reads a block labelled **Page number** as one number, in digits or Roman letters, and leaves
everything else in it out of the text. Label a running head **Page header** to keep its words.

## Page numbers by the book

**Page numbers by the book** is on by default. Layout reads the small blocks at the head and the foot of
every page as numbers with Tesseract, leaving out the dashes and rules beside the digits, and keeps what
each page read. A read is evidence of a place only on a page whose number in Order, from a section with
printed numbers or a label written by hand, is the number read, so a date or a chapter number does not
count. The pages of one side of the book that read their number in the same part of the page give one
place, the median of their frames.

A run over every page Layout went over finds the places again from what the pages read, and goes over
the pages a second time to name the numbers in them. A run over a few pages keeps the places most of the
other pages were given. **Measure the book** writes the places into **Page number places** of the recipe,
and from then on every run takes them from there and goes over each page once.

In each place Layout names the block that holds the number alone a **Page number**. When the number is
joined to a larger block, such as an ornament, Layout cuts it out and keeps the parts of that block that
hold ink. A pinned block that covers the middle of a place leaves the number there to you, and Layout
names nothing in that place.

Layout knows the places and not the number of the page, so on a page without a printed number it names
whatever reads as a number in the place, such as the year at the foot of a title page. Pin that block and
choose its type.
