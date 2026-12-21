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
