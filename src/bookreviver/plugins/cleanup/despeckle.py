"""Removing the specks of dust from a page that is black and white, without taking the dots of its letters.

``cleanup.despeckle`` reads the ink of a page, which is every pixel that is black, joins it into components of touching
pixels and removes the small ones. By default, the limit depends on the estimated line height of the
page, so the same strength does the same at any resolution of the scan. We use an ink-weighted median of
the heights of the components that are as tall as a letter or a mark, which is the band of heights between 0.5 % and 6 %
of the page, so the dots, which are many beside the stems of some pages, do not pull it down.

``strength`` is 1 to 3, as in ScanTailor. A component is a speck when its area is at most the square of a share of the
line height, a twentieth of it for strength 1, a eleventh for 2 and a seventh for 3. The dots of ``і`` and ``ї``,
the two dots of ``ё``, an accent, a quotation mark and a full stop are as small as dust, and a strong setting would take
them. With ``protect_diacritics`` a speck is kept when a letter lies within half a line height of it, above, below or
beside it, which is where every one of those marks stands. A speck farther from any letter than that, in a margin or a
wide gap, is removed. A narrow side reach can remove dust between letters while keeping the full vertical reach.

With a positive max_area_mm2, use the measured resolution to set an absolute area limit instead of strength.
Only pure black outside the picture regions is ink. This protects even black halftone dots on a mixed page.
The pixels that were removed are painted white, and written to ``mask.png`` as white on black, so the interface can show
what the step did.
"""

import unicodedata
from fractions import Fraction
from functools import partial
from math import isfinite
from typing import TYPE_CHECKING, Final, override

import cv2
import numpy as np
from PIL import Image
from pydantic import Field

from bookreviver.core.plugins import ModelUser
from bookreviver.domain.errors import ConflictError
from bookreviver.domain.margins import MM_PER_INCH
from bookreviver.domain.processors import OrderRule, ProcessorScope, ProcessorSpec, VersionOutput
from bookreviver.domain.stages import Stage
from bookreviver.domain.versions import VersionData
from bookreviver.plugins.cleanup.ink import InkProcessor
from bookreviver.plugins.kit.cv_image import WHITE, ink_height, scan_area, write_png
from bookreviver.plugins.kit.tess import (
    ANY_CONFIDENCE,
    FULL_CONFIDENCE,
    SYMBOL_LEVEL,
    LanguageParams,
    install_languages,
    recognized_symbols,
    tesseract,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from numpy.typing import NDArray
    from tesserocr import PyResultIterator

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
# How far a letter protects what is near it, as a share of the height of a line
PROTECT_REACH_SHARE: float = 0.5
# How far to each side a letter protects what is near it, at most a whole line height, and the narrow reach that takes
# the dust between letters while it still keeps a comma beside its letter
SIDE_REACH_LIMIT: float = 1.0
NARROW_SIDE_REACH: float = 0.15


# Unicode general categories distinguish printed symbols from marks.
# Other_Number includes superscript digits and vulgar fractions.
MARK_CATEGORIES = ('M', 'P')
NOTATION_CATEGORIES = ('S', 'No')
DOTTED_LETTERS = 'ij\N{CYRILLIC SMALL LETTER BYELORUSSIAN-UKRAINIAN I}\N{CYRILLIC SMALL LETTER JE}'
CANONICAL_COMPOSITION: Final = 'NFC'
CANONICAL_DECOMPOSITION: Final = 'NFD'
NO_EXTRA_CHARACTERS = ''


class DespeckleParams(LanguageParams):
    """How much is taken for dust, and whether the marks that belong to the letters are kept.

    :ivar protect_symbols: Retain recognised marks and dotted letters.
    :ivar protect_notation: Retain printed symbols and raised or lowered type.
    :ivar protected_characters: Additional case-sensitive characters.
    :ivar minimum_confidence: Minimum confidence for an OCR veto.
    :ivar max_area_mm2: Physical size limit, or zero for relative strength.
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
    max_area_mm2: float = Field(
        default=0.0,
        ge=0.0,
        allow_inf_nan=False,
        title='Maximum dust area, mm²',
        description='Zero uses Strength. Positive values require DPI. Dot and punctuation protection still apply.',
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
    protect_notation: bool = Field(
        default=False,
        title='Protect symbols and indices',
        description='Keep recognized Unicode symbols, fractions, superscripts and subscripts using Tesseract.',
    )
    protected_characters: str = Field(
        default=NO_EXTRA_CHARACTERS,
        title='Extra characters to protect',
        description='Enter individual OCR characters to keep, for example x or v. Case matters.',
    )
    minimum_confidence: float = Field(
        default=ANY_CONFIDENCE,
        ge=ANY_CONFIDENCE,
        le=FULL_CONFIDENCE,
        allow_inf_nan=False,
        title='Minimum OCR confidence (%)',
        description='Only protect recognized characters at or above this confidence. Zero accepts all.',
    )
    protect_diacritics: bool = Field(
        default=True,
        title='Protect dots and accents',
        description='Protect dots and accents up to half a letter height above or below the ink',
    )

    @property
    def uses_ocr(self) -> bool:
        """Request recognition only if a protection rule can use it.

        :returns: Whether a symbol can veto removal.
        :rtype: bool
        """
        return self.protect_symbols or self.protect_notation or bool(self.protected_characters)


def _pixel_limit(area: float, step_input: StepInput) -> int | None:
    """Convert a physical area to the largest admissible pixel count.

    :param area: Inclusive upper limit in square millimetres, zero for automatic size.
    :type area: float
    :param step_input: Resolution of the current image and its preview scale.
    :type step_input: StepInput
    :returns: An integer count, or None to use relative strength.
    :rtype: int | None
    :raises ConflictError: When the physical size of a pixel is unknown.
    """
    if not area:
        return None
    dpi = step_input.input_data.get(VersionData.DPI)
    if not isinstance(dpi, int | float) or isinstance(dpi, bool) or not isfinite(dpi) or dpi <= 0:
        message = 'Set the page DPI before removing dust by area, or set Maximum dust area to zero.'
        raise ConflictError(message)
    # Area scales quadratically. Compute once using exact decimal ratios so a
    # component exactly at the inclusive boundary cannot be lost to rounding.
    per_mm = Fraction(str(dpi)) * Fraction(str(step_input.scale)) / Fraction(str(MM_PER_INCH))
    return int(Fraction(str(area)) * per_mm**2)


class SpeckFinder:
    """Finds the specks of a page that is black on white.

    :ivar line_height: The height of a line of the page in pixels, which the size of a speck is counted in.
    """

    def __init__(self, ink: NDArray[np.bool_], params: DespeckleParams, *, pixel_limit: int | None = None) -> None:
        """Join the ink into components and work out the line height of the page.

        :param pixel_limit: Calibrated maximum area, excluded from the reference letters.
        :type pixel_limit: int | None
        :param ink: True where the pixel is black.
        :type ink: NDArray[np.bool_]
        :param params: The parameters of the step.
        :type params: DespeckleParams
        """
        self._params = params
        # Eight-connected labelling keeps diagonal strokes intact when testing the area of a component.
        _, labels, stats, _ = cv2.connectedComponentsWithStats(ink.astype(np.uint8), connectivity=8)
        self._labels = np.asarray(labels, dtype=np.int32)
        self._areas = np.asarray(stats[:, cv2.CC_STAT_AREA], dtype=np.int32)

        heights = stats[1:, cv2.CC_STAT_HEIGHT]
        page_height = ink.shape[0]
        candidates = (heights >= LETTER_MIN_SHARE * page_height) & (heights <= LETTER_MAX_SHARE * page_height)
        areas = self._areas[1:]

        if pixel_limit is not None:
            # In calibrated mode the dust area is already known. Even a dense
            # field of specks must have no vote in the reach used to save dots.
            candidates &= areas > pixel_limit

        measured = ink_height(heights[candidates].astype(np.float64), areas[candidates])
        self.line_height = measured or FALLBACK_LINE_SHARE * page_height
        self._limit = (
            pixel_limit
            if pixel_limit is not None
            else SPECK_AREA_SHARES[params.strength - MIN_STRENGTH] * self.line_height**2
        )

    def find(self, recognize: Callable[[], NDArray[np.bool_]] | None = None) -> tuple[NDArray[np.bool_], int]:
        """Find the specks to remove.

        :param recognize: Deferred OCR of marks in original coordinates.
        :type recognize: Callable[[], NDArray[np.bool_]] | None
        :returns: True for each pixel of a speck to remove, and the number of specks.
        :rtype: tuple[NDArray[np.bool_], int]
        """
        specks = self._areas <= self._limit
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
        # OCR can only veto removal. Run it after all other vetoes, still
        # using the complete original ink layer for recognition context.
        if recognize is not None and specks.any():
            protected = recognize()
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
        c in DOTTED_LETTERS or unicodedata.category(c).startswith(MARK_CATEGORIES)
        for c in unicodedata.normalize(CANONICAL_DECOMPOSITION, text)
    )


def protects_symbol(item: PyResultIterator, params: DespeckleParams, extra: frozenset[str]) -> bool:
    """Decide whether recognised ink must survive the area filter.

    :param item: Tesseract iterator positioned at a symbol.
    :type item: PyResultIterator
    :param params: Enabled protection rules and minimum confidence.
    :type params: DespeckleParams
    :param extra: User-selected characters in canonical composition.
    :type extra: frozenset[str]
    :returns: Whether to protect components intersecting this symbol.
    :rtype: bool
    """
    if item.Confidence(SYMBOL_LEVEL) < params.minimum_confidence:
        return False

    text = item.GetUTF8Text(SYMBOL_LEVEL)
    if not text:
        return False

    if params.protect_symbols and is_mark(text):
        return True

    # NFC equates composed and decomposed letters without equating case,
    # superscripts and ordinary digits as compatibility folding would.
    if extra and not extra.isdisjoint(unicodedata.normalize(CANONICAL_COMPOSITION, text)):
        return True

    # Indices can be ordinary letters in the OCR stream. Use Tesseract's
    # baseline classification instead of guessing a geometric threshold.
    return params.protect_notation and (
        item.SymbolIsSuperscript()
        or item.SymbolIsSubscript()
        or any(unicodedata.category(c).startswith(NOTATION_CATEGORIES) for c in text)
    )


class Despeckle(InkProcessor, ModelUser):
    """Removes the specks of dust from a black and white page."""

    params_model = DespeckleParams
    spec = ProcessorSpec(
        key='cleanup.despeckle',
        version='6',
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

    def _recognized(self, ink: NDArray[np.bool_], params: DespeckleParams) -> NDArray[np.bool_]:
        """Locate disconnected marks on the binary text layer without pictures.

        :param ink: Text pixels.
        :type ink: NDArray[np.bool_]
        :param params: Recognition language and symbol rules.
        :type params: DespeckleParams
        :returns: Mask of protected OCR symbols.
        :rtype: NDArray[np.bool_]
        """
        protected = np.zeros_like(ink)
        extra = frozenset(unicodedata.normalize(CANONICAL_COMPOSITION, params.protected_characters))
        with tesseract(self.settings, params.language) as engine:
            engine.SetImage(Image.fromarray(np.multiply(~ink, WHITE, dtype=np.uint8)))
            for item in recognized_symbols(engine=engine):
                if protects_symbol(item, params, extra):
                    left, top, right, bottom = item.BoundingBox(SYMBOL_LEVEL)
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
        limit = _pixel_limit(params.max_area_mm2, step_input)

        ink, _ = self.ink_of(image, step_input)
        # Generated margins are not evidence of font size. Both connected
        # components and OCR operate on the same measured scan, then the
        # mask is placed back in sheet coordinates for the editor.
        area = scan_area(step_input.input_data, ink.shape, step_input.scale)
        layer = ink[area]
        recognize = partial(self._recognized, layer, params) if params.uses_ocr else None
        local, count = SpeckFinder(layer, params, pixel_limit=limit).find(recognize)
        removed = local
        if local.shape != ink.shape:
            removed = np.zeros_like(ink)
            removed[area] = local
        cleaned = image.copy()
        cleaned[removed] = WHITE

        target = step_input.workdir / DESPECKLED_IMAGE_NAME
        write_png(cleaned, target, facts=step_input.input_data)

        mask = step_input.workdir / MASK_IMAGE_NAME
        write_png(np.multiply(removed, WHITE, dtype=np.uint8), mask)

        return self.finish(step_input, shown=target, samples=cleaned, data={VersionData.SPECKS: count}, mask=mask)
