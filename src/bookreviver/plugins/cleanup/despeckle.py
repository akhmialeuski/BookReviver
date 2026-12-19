"""Removing the specks of dust from a page that is black and white, without taking the dots of its letters.

``cleanup.despeckle`` reads the ink of a page, which is every pixel that is black, joins it into components of touching
pixels and removes the small ones. What is small is not a number of pixels but a share of the height of a line of the
page, so the same strength does the same at any resolution of the scan. The height of a line is the upper quartile of
the heights of the components that are as tall as a letter or a mark, which is the band of heights between 0.5 % and 6 %
of the page, so the dots, which are many beside the stems of some pages, do not pull it down.

``strength`` is 1 to 3, as in ScanTailor. A component is a speck when its area is at most the square of a share of the
line height, a twentieth of it for strength 1, a eleventh for 2 and a seventh for 3. The dots of ``і`` and ``ї``,
the two dots of ``ё``, an accent, a quotation mark and a full stop are as small as dust, and a strong setting would take
them. With ``protect_diacritics`` a speck is kept when a letter lies within half a line height of it, above, below or
beside it, which is where every one of those marks stands. A speck farther from any letter than that, in a margin or a
wide gap, is removed. A narrow side reach can remove dust between letters while keeping the full vertical reach.

Only pure black outside the picture regions is ink. This protects even black halftone dots on a mixed page.
The pixels that were removed are painted white, and written to ``mask.png`` as white on black, so the interface can show
what the step did.
"""

import unicodedata
from typing import TYPE_CHECKING, override

import cv2
import numpy as np
from PIL import Image
from pydantic import Field

from bookreviver.core.plugins import ModelUser
from bookreviver.domain.processors import OrderRule, ProcessorScope, ProcessorSpec, VersionOutput
from bookreviver.domain.stages import Stage
from bookreviver.domain.versions import VersionData
from bookreviver.plugins.cleanup.ink import InkProcessor
from bookreviver.plugins.kit.cv_image import WHITE, write_png
from bookreviver.plugins.kit.tess import SYMBOL_LEVEL, LanguageParams, install_languages, recognized_symbols, tesseract

if TYPE_CHECKING:
    from numpy.typing import NDArray

    from bookreviver.domain.step_settings import OcrLanguage
    from bookreviver.plugins.kit.cv_image import Samples
    from bookreviver.ports.processing import StepInput, StepResult

MASK_IMAGE_NAME: str = 'mask.png'
DESPECKLED_IMAGE_NAME: str = 'despeckled.png'
# The strengths the step has, and the area of a speck of each as a share of the square of the height of a line
MIN_STRENGTH: int = 1
MAX_STRENGTH: int = 3
DEFAULT_STRENGTH: int = 2
SPECK_AREA_SHARES: tuple[float, ...] = (0.0025, 0.008, 0.02)
# The heights a component has when it is a letter, as shares of the height of the page, and the line height of a page
# that has no such component
LETTER_MIN_SHARE: float = 0.005
LETTER_MAX_SHARE: float = 0.06
FALLBACK_LINE_SHARE: float = 0.015
UPPER_QUARTILE: float = 75.0
# How far a letter protects what is near it, as a share of the height of a line
PROTECT_REACH_SHARE: float = 0.5
# How far to each side a letter protects what is near it, at most a whole line height, and the narrow reach that takes
# the dust between letters while it still keeps a comma beside its letter
SIDE_REACH_LIMIT: float = 1.0
NARROW_SIDE_REACH: float = 0.15


class DespeckleParams(LanguageParams):
    """How much is taken for dust, and whether the marks that belong to the letters are kept.

    :ivar strength: 1 removes the smallest specks, 3 the largest.
    :ivar side_reach: How far beside a letter a speck is kept, in letter heights.
    :ivar protect_symbols: Whether the ink of the punctuation and accents Tesseract recognises is kept.
    :ivar protect_diacritics: Whether a speck near a letter is kept.
    """

    strength: int = Field(
        default=DEFAULT_STRENGTH,
        ge=MIN_STRENGTH,
        le=MAX_STRENGTH,
        title='Strength',
        description=f'How large a speck may be to be removed: {MIN_STRENGTH} is careful, {MAX_STRENGTH} is aggressive',
    )
    side_reach: float = Field(
        default=PROTECT_REACH_SHARE,
        ge=0.0,
        le=SIDE_REACH_LIMIT,
        title='Side protection in letter heights',
        description=f'Reduce to {NARROW_SIDE_REACH} for dust between letters. Check punctuation and slanted accents.',
    )
    protect_symbols: bool = Field(
        default=False,
        title='Protect recognized punctuation and accents',
        description='Use Tesseract to preserve the ink of recognized punctuation and accents.',
    )
    protect_diacritics: bool = Field(
        default=True,
        title='Protect dots and accents',
        description='Protect dots and accents up to half a letter height above or below the ink',
    )


class SpeckFinder:
    """Finds the specks of a page that is black on white.

    :ivar line_height: The height of a line of the page in pixels, which the size of a speck is counted in.
    """

    def __init__(self, ink: NDArray[np.bool_], params: DespeckleParams) -> None:
        """Join the ink into components and work out the line height of the page.

        :param ink: True where the pixel is black.
        :type ink: NDArray[np.bool_]
        :param params: The parameters of the step.
        :type params: DespeckleParams
        """
        self._params = params
        # Eight-connected labelling keeps diagonal strokes intact when testing the area of a component.
        _, labels, stats, _ = cv2.connectedComponentsWithStats(ink.astype(np.uint8), connectivity=8)
        self._labels = np.asarray(labels, dtype=np.int32)
        self._areas = stats[:, cv2.CC_STAT_AREA]
        heights = stats[1:, cv2.CC_STAT_HEIGHT]
        page_height = ink.shape[0]
        letters = heights[(heights >= LETTER_MIN_SHARE * page_height) & (heights <= LETTER_MAX_SHARE * page_height)]
        self.line_height = (
            float(np.percentile(letters, UPPER_QUARTILE)) if letters.size else FALLBACK_LINE_SHARE * page_height
        )

    def find(self, protected: NDArray[np.bool_] | None = None) -> tuple[NDArray[np.bool_], int]:
        """Find the specks to remove.

        :param protected: Recognized marks in original coordinates.
        :type protected: NDArray[np.bool_] | None
        :returns: True for each pixel of a speck to remove, and the number of specks.
        :rtype: tuple[NDArray[np.bool_], int]
        """
        limit = SPECK_AREA_SHARES[self._params.strength - MIN_STRENGTH] * self.line_height**2
        specks = self._areas <= limit
        specks[0] = False  # Label 0 is the background

        if self._params.protect_diacritics and specks.any():
            letters = ~specks
            letters[0] = False
            reach = 2 * round(PROTECT_REACH_SHARE * self.line_height) + 1
            across = 2 * round(self._params.side_reach * self.line_height) + 1
            # Rectangular dilation tests horizontal and vertical distance separately. Reducing side reach
            # removes dust between stems while keeping the vertical allowance for dots and accents.
            kernel = np.ones((reach, across), dtype=np.uint8)
            near = cv2.dilate(letters.astype(np.uint8)[self._labels], kernel)
            # Protect the entire component even if only one pixel touches a letter's neighbourhood.
            touching = specks[self._labels] & (near != 0)
            specks[self._labels[touching]] = False

        if protected is not None:
            # Keep complete connected components even when only part of a mark lies in the OCR box.
            specks[self._labels[protected]] = False

        return np.asarray(specks[self._labels], dtype=np.bool_), int(specks.sum())


def is_mark(text: str) -> bool:
    """Recognize punctuation, combining marks and inherently dotted letters.

    :param text: OCR symbol.
    :type text: str
    :returns: Whether to retain its disconnected ink.
    :rtype: bool
    """
    # Canonical decomposition exposes the accent on precomposed letters such as ё, ї and й.
    return any(
        c in 'ij\N{CYRILLIC SMALL LETTER BYELORUSSIAN-UKRAINIAN I}\N{CYRILLIC SMALL LETTER JE}'
        or unicodedata.category(c).startswith(('M', 'P'))
        for c in unicodedata.normalize('NFD', text)
    )


class Despeckle(InkProcessor, ModelUser):
    """Removes the specks of dust from a black and white page."""

    params_model = DespeckleParams
    spec = ProcessorSpec(
        key='cleanup.despeckle',
        version='3',
        title='Despeckle',
        summary='Removes dust and specks from the page',
        stage=Stage.CLEANUP,
        scope=ProcessorScope.PAGE,
        outputs=frozenset({VersionOutput.IMAGE, VersionOutput.MASK}),
        parameters=DespeckleParams.model_json_schema(),
        requires_after=(
            OrderRule(
                processor_key='cleanup.binarize',
                reason=(
                    'Despeckle removes the black specks of a black and white page, '
                    'so it cannot come before Binarization, which makes the page black and white.'
                ),
            ),
        ),
    )

    @override
    def install_models(self) -> None:
        """Download the Tesseract model of every language that protects the recognised symbols.

        :raises ConflictError: If the processor was given no settings, or a model cannot be downloaded or verified.
        """
        install_languages(self.settings)

    def _recognized(self, ink: NDArray[np.bool_], language: OcrLanguage) -> NDArray[np.bool_]:
        """Locate disconnected marks on the binary text layer without pictures.

        :param ink: Text pixels.
        :type ink: NDArray[np.bool_]
        :param language: Installed OCR language.
        :type language: OcrLanguage
        :returns: Mask of protected OCR symbols.
        :rtype: NDArray[np.bool_]
        """
        protected = np.zeros_like(ink)
        with tesseract(self.settings, language) as engine:
            engine.SetImage(Image.fromarray(np.multiply(~ink, WHITE, dtype=np.uint8)))
            for item in recognized_symbols(engine=engine):
                if is_mark(item.GetUTF8Text(SYMBOL_LEVEL) or '') and (box := item.BoundingBox(SYMBOL_LEVEL)):
                    left, top, right, bottom = box
                    protected[top:bottom, left:right] = True
        return protected

    @override
    def process(self, step_input: StepInput, image: Samples) -> StepResult:
        """Remove the specks and write the mask of what was removed.

        :param step_input: The image of the page and the parameters.
        :type step_input: StepInput
        :param image: The samples of the page.
        :type image: Samples
        :returns: One output holding the page and the mask, with the number of specks removed in its data.
        :rtype: StepResult
        """
        params = DespeckleParams.model_validate(step_input.params)
        ink, _ = self.ink_of(image, step_input)
        protected = self._recognized(ink, params.language) if params.protect_symbols else None

        removed, count = SpeckFinder(ink, params).find(protected)

        cleaned = image.copy()
        cleaned[removed] = WHITE

        target = step_input.workdir / DESPECKLED_IMAGE_NAME
        write_png(cleaned, target, facts=step_input.input_data)

        mask = step_input.workdir / MASK_IMAGE_NAME
        write_png(np.multiply(removed, WHITE, dtype=np.uint8), mask)

        return self.finish(step_input, shown=target, samples=cleaned, data={VersionData.SPECKS: count}, mask=mask)
