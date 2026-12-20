"""Locate printed symbols on the candidate ink shared by cleanup processors."""

from typing import TYPE_CHECKING

import numpy as np
from PIL import Image

from bookreviver.plugins.kit.cv_image import WHITE
from bookreviver.plugins.kit.tess import SYMBOL_LEVEL, recognized_symbols, tesseract

if TYPE_CHECKING:
    from collections.abc import Callable

    from numpy.typing import NDArray
    from tesserocr import PyResultIterator

    from bookreviver.domain.step_settings import OcrLanguage
    from bookreviver.ports.processing import ProcessorSettings


def symbol_mask(
    ink: NDArray[np.bool_],
    settings: ProcessorSettings | None,
    language: OcrLanguage,
    *,
    accept: Callable[[PyResultIterator], bool] | None = None,
) -> NDArray[np.bool_]:
    """Locate recognised print in the same coordinate system as the connected components.

    :param ink: Candidate text layer without illustrations.
    :type ink: NDArray[np.bool_]
    :param settings: Local model directory configuration.
    :type settings: ProcessorSettings | None
    :param language: Trained language code.
    :type language: OcrLanguage
    :param accept: Restrict protection to selected symbols, or keep every nonblank reading.
    :type accept: Callable[[PyResultIterator], bool] | None
    :returns: Union of accepted symbol rectangles.
    :rtype: NDArray[np.bool_]
    """
    protected = np.zeros_like(ink)
    with tesseract(settings, language) as engine:
        engine.SetImage(Image.fromarray(np.multiply(~ink, WHITE, dtype=np.uint8)))
        for item in recognized_symbols(engine=engine):
            # Symbol boxes include disconnected parts of the glyph. Word boxes
            # would also protect unrelated spots in the gaps between letters.
            valid = accept(item) if accept else bool((item.GetUTF8Text(SYMBOL_LEVEL) or '').strip())
            if valid:
                left, top, right, bottom = item.BoundingBox(SYMBOL_LEVEL)
                protected[top:bottom, left:right] = True
    return protected
