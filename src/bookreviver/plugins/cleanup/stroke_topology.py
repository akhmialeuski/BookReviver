"""Parallel digital simple-point tests for smoothing printed ink."""

from functools import cache
from itertools import product
from typing import TYPE_CHECKING

import cv2
import numpy as np

if TYPE_CHECKING:
    from numpy.typing import NDArray

# The complementary adjacency pair keeps diagonal ink connected, while paper
# cannot pass through the same corner. OpenCV counts label zero separately.
INK_CONNECTIVITY = 8
PAPER_CONNECTIVITY = 4
BACKGROUND_LABEL = 0
SINGLE_COMPONENT = 1
ENDPOINT_NEIGHBOURS = 1
CENTRE = 1
SIDE = CENTRE * 2 + 1
NEIGHBOURS = SIDE * SIDE - 1
RING = np.ones((SIDE, SIDE), dtype=np.bool_)
RING[CENTRE, CENTRE] = False
AXIAL = cv2.getStructuringElement(cv2.MORPH_CROSS, (SIDE, SIDE)).astype(np.bool_) & RING
# Each neighbour is fixed white, fixed black or a possible flip.
FIXED_STATES = (False, True)
CHANGING = len(FIXED_STATES)
RADIX = CHANGING + 1
# Correlation encodes a row-major neighbourhood as a base-three index.
# The largest code is 3**8 - 1, exactly representable by signed int16.
KERNEL = np.zeros((SIDE, SIDE), dtype=np.float32)
KERNEL[RING] = RADIX ** np.arange(NEIGHBOURS)[::-1]


def _simple(bits: tuple[bool, ...]) -> bool:
    """Test a local configuration with the centre excluded from both layers.

    :param bits: Eight neighbours in row-major order.
    :type bits: tuple[bool, ...]
    :returns: Whether flipping the centre preserves topology and stroke tips.
    :rtype: bool
    """
    if sum(bits) <= ENDPOINT_NEIGHBOURS:
        return False

    ink = np.zeros_like(RING)
    ink[RING] = bits
    count, _ = cv2.connectedComponents(ink.astype(np.uint8), connectivity=INK_CONNECTIVITY)
    if count - 1 != SINGLE_COMPONENT:
        return False

    # Only four-connected white components incident on the centre can be
    # joined or split. A white corner alone cannot reach the centre.
    paper = (RING & ~ink).astype(np.uint8)
    _, labels = cv2.connectedComponents(paper, connectivity=PAPER_CONNECTIVITY)
    touching = set(labels[AXIAL].tolist())
    touching.discard(BACKGROUND_LABEL)
    return len(touching) == SINGLE_COMPONENT


@cache
def _safe_patterns() -> NDArray[np.bool_]:
    """Extend binary simple-point tests to every possible set of simultaneous neighbours.

    :returns: A read-only table indexed by eight ternary states.
    :rtype: NDArray[np.bool_]
    """
    patterns = product(FIXED_STATES, repeat=NEIGHBOURS)
    table = np.fromiter((_simple(bits) for bits in patterns), dtype=np.bool_).reshape((len(FIXED_STATES),) * NEIGHBOURS)
    # A changing neighbour may already have flipped in a serial execution.
    # Both values must be safe. Expanding each axis by conjunction proves
    # every accepted parallel change safe in every possible serial order.
    for axis in range(NEIGHBOURS):
        either = table.all(axis=axis, keepdims=True)
        table = np.concatenate((table, either), axis=axis)
    result = table.ravel()
    result.flags.writeable = False
    return result


def preserve_strokes(ink: NDArray[np.bool_], proposed: NDArray[np.bool_]) -> NDArray[np.bool_]:
    """Accept smoothing changes only where independent of all other candidate flips.

    :param ink: Binary classifier result.
    :type ink: NDArray[np.bool_]
    :param proposed: Gaussian edge treatment of that result.
    :type proposed: NDArray[np.bool_]
    :returns: Smoothed ink with the same components and counters.
    :rtype: NDArray[np.bool_]
    """
    states = ink.astype(np.uint8)
    states[ink != proposed] = CHANGING
    # Constant white padding connects exterior paper. Reflection would
    # fabricate another stroke at a cropped page edge.
    codes = np.asarray(cv2.filter2D(states, cv2.CV_16S, KERNEL, borderType=cv2.BORDER_CONSTANT), dtype=np.int16)
    return np.where(_safe_patterns()[codes], proposed, ink)
