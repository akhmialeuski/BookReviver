# Correcting paper on a single page

Open **Background > Paper and illumination** and scroll to **This page**.
The tools use the input to this step. Run Geometry and Layout before choosing a sample.
If you change the crop or scale later, check the strokes again.

* **Pick paper colour** reads the colour of one pixel of the picture shown and pins it on
  the page: the page's **Paper** becomes **A colour you pick** with that colour. Click an
  unprinted area away from shadows, stains and text. The colour is read once, so a later
  crop that moves the page does not change it. The picture shown is a compressed copy of
  the input, so the colour can differ from the scan by a few levels.
* **Protect ink** keeps the original scan under the green stroke. Use it for marginalia,
  faint accents or a stamp that Layout missed. Include only the detail you need.
  The brush preserves any dirt or shadow inside its footprint too.
* **Clean stain** replaces everything under the red stroke with the target paper colour.
  It can erase letters and artwork. Reduce the brush diameter for small spots.
* Click for a dot or drag to draw. At a crossing the last stroke wins. A stroke that reaches
  past the edge of the page is cut at the edge. **Undo stroke** removes the latest stroke.
  **Use recipe colour** takes the picked colour back from the page and keeps both brushes.

The brushes take precedence over picture polygons. Corrected pixels stay out of the
illumination estimate. A page with a picked colour gives no paper sample, so it also stays
out of the automatic book colour calculation. Running Background on all pages reuses each
page's own edits and settings.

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
