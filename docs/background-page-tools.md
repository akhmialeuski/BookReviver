# Correcting paper on a single page

Open **Background → Paper and illumination** and scroll to **This page**.
The tools use the input to this step. Run Geometry and Layout before choosing a sample.
If you change the crop or scale later, check the positions again.

* **Pick paper colour** samples one pixel. Click an unprinted area away from shadows,
  stains and text. The page stores the location and reads the colour again on each run.
  A reduced preview can mix adjacent pixels. Check the full result near fine details.
* **Protect ink** keeps the original scan under the green stroke. Use it for marginalia,
  faint accents or a stamp that Layout missed. Include only the detail you need.
  The brush preserves any dirt or shadow inside its footprint too.
* **Clean stain** replaces everything under the red stroke with the target paper colour.
  It can erase letters and artwork. Reduce the brush diameter for small spots.
* Click for a dot or drag to draw. At a crossing the last stroke wins. **Undo stroke**
  removes the latest stroke. **Use recipe colour** clears the sample and keeps both brushes.

The brushes take precedence over picture polygons. Corrected pixels stay out of the
illumination estimate. A page with a picked sample also stays out of the automatic
book colour calculation. Running Background on all pages reuses each page's own edits.

For a colour stamp in Cleanup, choose **Mixed**, enable **Use picture zones from Layout
and Background** and turn on **Keep original picture colours**. With colour preservation
off, Cleanup can adjust brightness inside protected illustrations. Pure black and white
output cannot retain a colour stamp.

## Reproducing the example

Run the integration test in `tests/integration/plugins/background/test_corrections.py`.
The full-size and half-size cases include a dark gutter, a coloured stamp, a printed line
and a stain. Compare `source.png`, `paper.png` and `binarized.png` in the test directory.
The test checks the ink and the cleared areas separately with smoothing disabled.
The browser test in `frontend/e2e/paper-tools.spec.ts` captures the editor after a reload.
