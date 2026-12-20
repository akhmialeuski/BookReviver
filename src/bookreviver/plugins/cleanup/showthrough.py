"""Retain weak stroke edges by binary reconstruction from dark ink on the same scan."""

from typing import TYPE_CHECKING

import cv2
import numpy as np
from attrs import frozen

from bookreviver.plugins.cleanup.stroke_topology import INK_CONNECTIVITY
from bookreviver.plugins.kit.cv_image import BACKGROUND_ONLY_LABELS, BLACK, WHITE

if TYPE_CHECKING:
    from collections.abc import Callable

    from numpy.typing import NDArray

    from bookreviver.plugins.kit.cv_image import Samples


@frozen(kw_only=True)
class Reconstruction:
    """Evidence for a candidate before the layout guard restores missing print.

    :ivar threshold: Last intensity in the darker class.
    :ivar rescued_components: Number of weak components covered by recognised symbols.
    :ivar excluded_components: Number of foreground components without a marker.
    """

    threshold: float
    excluded_components: int
    rescued_components: int


def reconstruct(
    gray: Samples,
    ink: NDArray[np.bool_],
    selection: Samples | None,
    recognize: Callable[[NDArray[np.bool_]], NDArray[np.bool_]] | None = None,
) -> tuple[NDArray[np.bool_], Reconstruction | None]:
    """Reconstruct classified ink from dark markers inside the text area.

    :param gray: Tone evidence before binarization.
    :type gray: Samples
    :param ink: Candidate ink after edge treatment.
    :type ink: NDArray[np.bool_]
    :param selection: Printable samples excluding artwork and margins, or None for the entire scan.
    :type selection: Samples | None
    :param recognize: Optional symbol locator, called only for a nonempty rejection set.
    :type recognize: Callable[[NDArray[np.bool_]], NDArray[np.bool_]] | None
    :returns: Retained ink and the measured separation, or unchanged ink without sufficient evidence.
    :rtype: tuple[NDArray[np.bool_], Reconstruction | None]
    """
    active = np.ones_like(gray) if selection is None else np.ascontiguousarray(selection)
    source = np.ascontiguousarray(gray)

    low, high, _, _ = cv2.minMaxLoc(source, mask=active)
    if low == high:
        return ink, None

    # Otsu maximizes between-class variance on real text-area samples. No intensity
    # tuned to a particular scanner or paper colour enters the marker threshold.
    threshold, _ = cv2.thresholdWithMask(
        source, np.empty_like(source), active, BLACK, WHITE, cv2.THRESH_BINARY | cv2.THRESH_OTSU
    )

    # Connected-component selection is binary geodesic reconstruction at convergence.
    # Keep every weak pixel connected to a marker, including diagonal serifs. A print
    # component crossing the selection boundary is never split or discarded.
    marker = (source <= threshold) & ink & (active != 0)
    if not marker.any():
        return ink, None

    count, components = cv2.connectedComponents(ink.astype(np.uint8), connectivity=INK_CONNECTIVITY)
    labels = np.asarray(components, dtype=np.int32)
    keep = np.zeros(count, dtype=np.bool_)
    keep[labels[marker | (ink & (active == 0))]] = True
    excluded = count - BACKGROUND_ONLY_LABELS - int(np.count_nonzero(keep))

    rescued = 0
    if excluded and recognize is not None:
        # Recognise before suppression so a detached accent still contributes to its
        # letter. Restore whole labels, never fill OCR rectangles with new ink.
        keep[labels[recognize(ink & (active != 0)) & ink]] = True
        remaining = count - BACKGROUND_ONLY_LABELS - int(np.count_nonzero(keep))
        rescued = excluded - remaining
        excluded = remaining

    evidence = Reconstruction(threshold=float(threshold), excluded_components=excluded, rescued_components=rescued)
    return (keep[labels] if excluded else ink), evidence
