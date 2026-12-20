"""Cached text and picture layers of one raster during binarization."""

from functools import cached_property
from typing import TYPE_CHECKING

import cv2
import numpy as np
from attrs import Factory, define

from bookreviver.plugins.cleanup.density import KEEP_STAINS, TwoDyes, three_dyes
from bookreviver.plugins.kit.cv_image import COLOR_PLANES
from bookreviver.plugins.kit.illumination import divide_light, paper_field
from bookreviver.plugins.kit.pictures import fitted_light, level_light

if TYPE_CHECKING:
    from numpy.typing import NDArray

    from bookreviver.plugins.cleanup.binarize_params import CommonParams
    from bookreviver.plugins.cleanup.output_raster import OutputRaster, PictureGrid
    from bookreviver.plugins.cleanup.showthrough import Reconstruction
    from bookreviver.plugins.cleanup.smoothing_check import SmoothingCheck
    from bookreviver.plugins.kit.cv_image import Samples
    from bookreviver.plugins.kit.pictures import Planes


@define
class InkEvidence:
    """What the binarization of a page found out on the way, which its version records.

    The layer of the text of a mixed page shares it with the whole page, so what the text layer finds reaches the
    version without being copied back.

    :ivar threshold: The threshold Otsu found, or None for another method or before it runs.
    :ivar picture_grid: The grid an enlarged mixed page maps its pictures by, or None when the pictures keep the cells
                        of the scan.
    :ivar recovered: The layout blocks whose print the step brought back after the stains or the show-through took it.
    :ivar reconstruction: What the suppression of the show-through kept and removed, or None when it did not run.
    :ivar check: What the recognition of the text said of the smoothing, or None when the smoothing was not checked.
    """

    threshold: float | None = None
    picture_grid: PictureGrid | None = None
    recovered: list[int] = Factory(list)
    reconstruction: Reconstruction | None = None
    check: SmoothingCheck | None = None


class ScanTones:
    """Share the paper estimate within one page and keep a separate, unmodified source for illustrations.

    :ivar raster: The enlarged scan and its place on the sheet.
    :ivar page: The sheet at the resolution of the output, never changed, from which the pictures are taken.
    :ivar area: The rows and the columns of the sheet the scan covers.
    :ivar params: The parameters of the step.
    :ivar artwork: The pictures kept out of the paper estimate and of the neighbourhoods of a local threshold, or None
                   when nothing is kept out.
    :ivar evidence: What the binarization found out on the way, which the version records.
    :ivar corrected: The sheet with its shadows corrected, or the sheet itself when no correction is asked.
    :ivar gray: The corrected sheet in one channel.
    """

    def __init__(
        self,
        raster: OutputRaster,
        params: CommonParams,
        *,
        page: Samples | None = None,
        artwork: Samples | None = None,
        evidence: InkEvidence | None = None,
    ) -> None:
        """Keep the input at output resolution.

        :param raster: Enlarged scan and its placement.
        :type raster: OutputRaster
        :param params: Choices for stain removal and pictures.
        :type params: CommonParams
        :param page: The sheet to read, or None for the sheet of the raster.
        :type page: Samples | None
        :param artwork: The pictures kept out of the paper estimate, or None when nothing is kept out.
        :type artwork: Samples | None
        :param evidence: What another reading of the same page records, to share with it, or None for a reading of
                         its own.
        :type evidence: InkEvidence | None
        """
        # Never overwrite the colour original. Mixed mode and Heron still need the source
        # artwork even when the classifier reads corrected reflectance.
        self.raster = raster
        self.page = raster.page if page is None else page
        self.area = raster.area
        self.params = params
        self.artwork = artwork
        self.evidence = InkEvidence() if evidence is None else evidence

    @cached_property
    def background(self) -> Samples | Planes:
        """Shared illumination for the density model and the colour illustration layer.

        :returns: Estimated paper colour in scanner units.
        :rtype: Samples | Planes
        """
        image = self.page[self.area]
        if self.params.illumination_span:
            return paper_field(
                image,
                self.params.illumination_span * self.raster.ratio,
                edge_ink=self.params.edge_ink,
                protected=self.artwork,
            )
        return fitted_light(image, protected=self.artwork)

    @cached_property
    def corrected(self) -> Samples:
        """Page after optional morphological flat-field correction.

        :returns: Corrected page or the original.
        :rtype: Samples
        """
        if not self.params.illumination_span:
            return self.page
        return self.raster.sheet(divide_light(self.page[self.area], self.background))

    @cached_property
    def gray(self) -> Samples:
        """Grayscale input for thresholding without stain separation.

        :returns: Single channel image.
        :rtype: Samples
        """
        page = self.corrected
        if page.ndim == COLOR_PLANES:
            return np.asarray(cv2.cvtColor(page, cv2.COLOR_BGR2GRAY), dtype=np.uint8)
        return page

    @cached_property
    def balanced_gray(self) -> Samples:
        """Flat-field corrected gray scan in sheet coordinates.

        :returns: White background with corrected gray samples.
        :rtype: Samples
        """
        return self.gray if self.params.illumination_span else self.raster.sheet(level_light(self.gray[self.area]))

    @cached_property
    def balanced(self) -> Samples:
        """Compute the full colour correction at most once and only when needed.

        :returns: Paper-normalised samples.
        :rtype: Samples
        """
        if self.params.illumination_span:
            return self.corrected
        return self.raster.sheet(level_light(image=self.page[self.area], background=self.background))

    def restore_canvas(self, ink: NDArray[np.bool_]) -> NDArray[np.bool_]:
        """Put the classified scan back onto its full sheet with unprinted padding.

        :param ink: Ink within the physical scan.
        :type ink: NDArray[np.bool_]
        :returns: Ink at sheet coordinates.
        :rtype: NDArray[np.bool_]
        """
        if ink.shape == self.page.shape[:2]:
            return ink
        result = np.zeros(self.page.shape[:2], dtype=np.bool_)
        result[self.area] = ink
        return result

    def ink_plane(self) -> Samples:
        """Apply stain separation before the selected threshold, only to the text layer.

        :returns: A single channel for the threshold algorithm.
        :rtype: Samples
        """
        if self.params.stain_strength == KEEP_STAINS or self.page.ndim != COLOR_PLANES:
            return self.gray

        params = self.params
        dyes = (
            three_dyes(params.ink_rgb, params.stain_rgb, params.second_stain_rgb, params.paper_rgb)
            if params.two_stains
            else TwoDyes(params.ink_rgb, params.stain_rgb, params.paper_rgb)
        )
        return self.raster.sheet(
            dyes.separate(
                self.page[self.area], params.stain_strength, background=self.background, bounded=params.bound_stains
            )
        )
