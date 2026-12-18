"""Locate printed symbols on the candidate ink shared by cleanup processors."""

from typing import TYPE_CHECKING, cast

import numpy as np
from PIL import Image
from tesserocr import RIL, iterate_level

from bookreviver.plugins.kit.cv_image import WHITE
from bookreviver.plugins.kit.tess import tesseract

if TYPE_CHECKING:
    from collections.abc import Callable

    from numpy.typing import NDArray
    from tesserocr import PyResultIterator

    from bookreviver.ports.processing import ProcessorSettings


def symbol_mask(
    ink: NDArray[np.bool_],
    settings: ProcessorSettings | None,
    language: str,
    *,
    accept: Callable[[PyResultIterator], bool] | None = None,
) -> NDArray[np.bool_]:
    """Locate recognised print in the same coordinate system as the connected components.

    :param ink: Candidate text layer without illustrations.
    :type ink: NDArray[np.bool_]
    :param settings: Local model directory configuration.
    :type settings: ProcessorSettings | None
    :param language: Trained language code.
    :type language: str
    :param accept: Restrict protection to selected symbols, or keep every nonblank reading.
    :type accept: Callable[[PyResultIterator], bool] | None
    :returns: Union of accepted symbol rectangles.
    :rtype: NDArray[np.bool_]
    """
    protected = np.zeros_like(ink)
    level = cast('RIL', RIL.SYMBOL)
    with tesseract(settings, language) as engine:
        engine.SetImage(Image.fromarray(np.multiply(~ink, WHITE, dtype=np.uint8)))
        if engine.Recognize() and (iterator := engine.GetIterator()):
            for item in iterate_level(iterator, level):
                # Symbol boxes include disconnected parts of the glyph. Word boxes
                # would also protect unrelated spots in the gaps between letters.
                valid = accept(item) if accept else bool((item.GetUTF8Text(level) or '').strip())
                if valid and (box := item.BoundingBox(level)):
                    left, top, right, bottom = box
                    protected[top:bottom, left:right] = True
    return protected
