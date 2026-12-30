# One sheet for text and illustrations

In Geometry > Margins, leave **Page width** and **Page height** at zero for automatic sizing.
Run Geometry on the whole book after changing its format. The participating recipes use the same
measurements and share automatic sheet dimensions. Use the same margins in each recipe to give
the text block the same space. Inner and outer margins follow the page side.

When the printer specifies one dimension, enter it in any participating recipe and leave the
other dimension automatic. Geometry applies the fixed dimension before estimating the other.
It accounts for the margins, then reduces oversized blocks uniformly. A short page can still
have empty space below the last line. The calculation preserves the proportions of the scan.

A single-page rerun uses the format already rendered on other pages. A plate with **Keep original
type size** can supply the sheet dimensions and resolution. Its type settings are excluded when
selecting body type for a text page. If no other body type remains, Geometry uses fresh text measurements.

## When to check the settings

- With no reliable DPI, millimetres are relative to a nominal block. Supply the resolution for physical print sizes.
- If two recipes specify different widths or heights, an automatic recipe cannot choose between them.
  Match the conflicting values or clear the extra value. Fully explicit formats can differ intentionally.
- If a speck or a shadow extends the content frame, check Select content. Geometry fits the supplied frame.
- **Measure the book** explicitly recomputes settings. Use an ordinary Geometry run to keep a dimension fixed.
- Text size sets the type of the book: **Book DPI**, the letter and line height, and **Keep original type size**.
  **Measure by** chooses between reference characters, read by Tesseract, and lines of text, taken from the ink.
- **Measure the book** writes the type and the sheet together: it sizes the sheet by the factor each page gets from
  the letter height, line height and **Book DPI** it writes, so the pages need no run between a change of the type and
  the measure.
- Text size measures the type in the frame of Select content. If a frame is wrong for the type, such as one that takes
  in a table set smaller than the text, redraw it on Select content. A box redrawn on Margins only places the content
  on the page.

## Detached notes and running heads

Run Select content, Text size and Margins in that order. In Text size, **Maximum reduction for
detached notes (%)** controls how much room to reserve for the complete selection when estimating
an automatic sheet height. Zero keeps the existing calculation. A positive value activates Docling
Heron on the selected page. **Measure only the main type** separately controls which letters
Tesseract measures. When both options are enabled they share one layout detection.

Heron labels are predictions. The geometric test clips them to the selection and groups overlapping
vertical intervals across all columns. Only outer bands consisting entirely of footnotes, page
headers or page footers can be set aside. Overlapping text, tables, captions and pictures stay in
the estimate. A band that more than half of the text pages set aside, such as a running head, counts
as part of the ordinary page, so only a page that sets aside more than that is sized by its main
text. A band on exactly half of the pages is not part of it. A manually redrawn Margins frame
replaces the estimate.

The complete frame is always rendered. For a reduction limit of 8%, the automatic height reserves
at least 92% of each eligible annotated frame after type and resolution adjustment and after the
frame is fitted to the width of the sheet, fixed or automatic. This lower bound applies even if
the page falls outside the requested coverage. At 100% there is no reserve. These percentages
concern height only. A narrow sheet, fixed height, reference page or previously rendered format on
a partial run can still require more reduction. Check the size warnings after running the whole book.

For example, a test with 17 ordinary blocks and 7 annotated blocks from the same scan gave the
following results. The full selection was 522 × 917 px and the body occupied 731 px vertically.

| Maximum reduction | Sheet in pixels | Scale of the annotated page |
| ----------------- | --------------- | --------------------------- |
| Off               | 653 × 1048      | 100%                        |
| 8%                | 653 × 975       | 92.08%                      |
| 100%              | 653 × 862       | 79.76%                      |

The example uses repeated measurements from the repository fixture book_clean_page.jpg.

## A representative frame for the whole book

In **Geometry → Margins**, enable **Use a representative text block** in one participating
recipe, save it and run Geometry on all pages. Leave both sheet dimensions and the reference
page at zero for a fully automatic choice. Use the same inner, outer, top and bottom margins
on text recipes. The reserved rectangle then stays the same even when a chapter ends early.
Left and right pages mirror the inner and outer margins. A deliberately different margin
in a recipe or a page edit still applies.

This option first finds the most representative page. The selector compares eligible text
blocks after resolution and type adjustments and any fixed-axis fit. For each candidate it
sums the absolute differences in width and height from every page on the output pixel grid.
The candidate with the lowest sum is the Manhattan medoid. Ties favour the larger area and
then the greater width. Sorting each axis once keeps the cost at O(n log n).

The frame then holds the ordinary pages whole. A page whose width and height both lie
within 5% of the medoid is ordinary. Short pages and tall selections pull the first medoid
towards them, so it is taken again over the ordinary pages alone until it settles. The
frame takes the largest width and the largest height among the ordinary pages, at their
fractional dimensions.

The full pages of one format differ by a few pixels, so a frame of the exact size of the
medoid would reduce every page above the middle. In 20 simulated books of 120 full pages,
drawn uniformly 801-892 px wide and 1331-1477 px high, such a frame reduces a median of 89
pages. The frame of the ordinary pages reduces a median of 10.5, at the far edges of the
spread, and none of them below 97.1% of its size.

Short paragraphs, notes, plates and detached numbers lie outside the reach, so the frame
never takes their size. Many of them can still lower it by a few pixels when the full pages
are spread evenly: with 60 short pages added to each of those books the median is 19.5
reduced pages. With a bell-shaped spread it stays at 0. If a book mixes several formats without a clear majority, check the chosen
frame. Set a reference page explicitly when the most representative format is unsuitable.

The option takes precedence over coverage and minimum area. An explicit reference page,
fixed sheet dimensions and the configured reserve for detached notes still apply.
Oversized selections shrink proportionally and are marked for review. Inspect their type
size before accepting a compact format. A partial run retains the existing sheet.
This setting is off by default to preserve the sizing policy of existing recipes.

With five 518 × 728 blocks, one 518 × 412 ending and three 518 × 917 selections at 300 DPI,
the default margins gave an 814 × 1213 sheet with full coverage and 814 × 1024 with the
representative frame. An ordinary block retained its pixels on both sides of the spread.
The taller selections retained about 79.47% of their size with no note reserve.

## When a spot pulls the frame into the gutter

Both methods of **Select content** leave a mark in a side margin out of the frame. A lone speck
or pencil cross beside the lines of text is no text. A word or a note printed in the margin is
wider, numbers printed in a series down the margin share an edge, and a large initial is taller,
so all of them stay. A pen stroke that starts on a line of text and runs out into the margin is
dropped too, with the glyph it touches, unless it encloses other print as a printed frame does.
This holds for a stroke drawn almost level as well, once it is as wide as a line of text. The page
is marked for review whenever a mark is dropped, because a note written by hand can look the same.

Known limits: a level stroke shorter than ten glyph heights stays in the frame, and so does a speck
on the row of a heading that stands apart from the other lines, which is kept as a running head
is. A lone printed capital about three glyph heights tall and light in its box can be taken for a
small cross, and the review shows it.

For a spot the closing joins to a word, in Geometry open **Select content** and choose **By the
blocks of ink and Docling Heron**. Run it on a sample page, then on the book before measuring the
common sheet. Existing manual frames take precedence.

To group words into lines, the detector closes narrow gaps in the ink mask. This can join
a stain to the first or last word. With Heron enabled, Select content checks the original
ink of the retained blocks for empty columns. It can exclude an outer strip separated by
white paper when the strip lies alongside body text and overlaps no detected region.
The scan itself stays unchanged. A frame that excludes ink is marked for review because
a handwritten note can look like an isolated stain.

Check the result before accepting it. A stain that touches a letter or falls inside a
detected paragraph can still widen the frame. Adjust the frame by hand in that case.
