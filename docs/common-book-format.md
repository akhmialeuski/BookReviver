# One sheet for text and illustrations

In Geometry → Margins, leave **Page width** and **Page height** at zero for automatic sizing.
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
