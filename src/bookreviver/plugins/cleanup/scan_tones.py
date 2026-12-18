"""Cached text and picture layers of one raster during binarization."""

from functools import cached_property
from typing import TYPE_CHECKING

import cv2
import numpy as np

from bookreviver.plugins.cleanup.density import KEEP_STAINS, ink_weights, separate_ink, three_dyes
from bookreviver.plugins.kit.cv_image import COLOR_PLANES, WHITE
from bookreviver.plugins.kit.illumination import paper_field
from bookreviver.plugins.kit.pictures import fitted_light, level_light

if TYPE_CHECKING:
    from numpy.typing import NDArray

    from bookreviver.plugins.cleanup.binarize_params import CommonParams
    from bookreviver.plugins.cleanup.output_raster import OutputRaster, PictureGrid
    from bookreviver.plugins.cleanup.showthrough import Reconstruction
    from bookreviver.plugins.cleanup.smoothing_check import SmoothingCheck
    from bookreviver.plugins.kit.cv_image import Samples
    from bookreviver.plugins.kit.pictures import Planes


class ScanTones:
    """Share the paper estimate within one page and keep a separate, unmodified source for illustrations."""

    def __init__(self, raster: OutputRaster, params: CommonParams) -> None:
        """Keep the input at output resolution.

        :param raster: Enlarged scan and its placement.
        :type raster: OutputRaster
        :param params: Choices for stain removal and pictures.
        :type params: CommonParams
        """
        # Never overwrite the colour original. Mixed mode and Heron still need the source
        # artwork even when the classifier reads corrected reflectance.
        self.raster = raster
        self.page = raster.page
        self.area = raster.area
        self.params = params
        self.threshold: float | None = None
        self.picture_grid: PictureGrid | None = None
        self.artwork: Samples | None = None
        self.recovered: list[int] = []
        self.reconstruction: Reconstruction | None = None
        self.check: SmoothingCheck | None = None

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
        values = cv2.divide(self.page[self.area], np.maximum(self.background, 1), scale=WHITE)
        return self.raster.sheet(np.asarray(values, dtype=np.uint8))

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
        scan = self.page[self.area]
        if params.two_stains:
            dyes = three_dyes(params.ink_rgb, params.stain_rgb, params.second_stain_rgb, params.paper_rgb)
            return self.raster.sheet(
                dyes.separate(scan, params.stain_strength, background=self.background, bounded=params.bound_stains)
            )
        return self.raster.sheet(
            separate_ink(
                scan=scan,
                background=self.background,
                projections=ink_weights(sample=params.stain_rgb, ink_rgb=params.ink_rgb, paper=params.paper_rgb),
                strength=params.stain_strength,
                bounded=params.bound_stains,
            )
        )
