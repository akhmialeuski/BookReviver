"""Compare independent edge curls with a direct least-squares oracle and unseen rules."""

from itertools import product
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from bookreviver.domain.step_settings import DewarpMethod
from bookreviver.domain.versions import VersionData
from bookreviver.plugins.geometry.corner_fit import (
    FLAT_WIDTH,
    MAX_GUTTER_PERCENT,
    MIN_GUTTER_PERCENT,
    PERCENT,
    corner_widths,
)
from bookreviver.plugins.geometry.dewarp import Dewarp
from tests.harness.images.runner import run_on

PAGE_WIDTH, PAGE_HEIGHT = 1000, 1200
PAPER_LEFT, PAPER_WIDTH = 50, 900
PIXEL_CENTRE = 0.5
TOP, BOTTOM = 95, 1090
TOP_SLOPE, BOTTOM_SLOPE = 20, -12
TOP_BENDS = (72, -55)
BOTTOM_BENDS = (-51, -74)
TOP_WIDTHS = (12, 39)
BOTTOM_WIDTHS = (33, 16)
RULE_INTERVALS, RULE_RADIUS = 10, 3
PAPER_TONE, DARK_TONE = 240, 15
THRESHOLD = (PAPER_TONE + DARK_TONE) / 2
EDGE_INSET = 5
INTERIOR = slice(PAPER_LEFT + EDGE_INSET, PAPER_LEFT + PAPER_WIDTH - EDGE_INSET)
MIDDLE_RULE = slice(550, 650)
EDGE_ERROR_PX = 1
RULE_ERROR_PX = 2
KNOT_ERROR_PERCENT = PERCENT / PAPER_WIDTH
NOISE_SEED = 254
# Exactly one column per percent makes the oracle cover both knot grids.
SAMPLE_COUNT = PERCENT


def test_joint_search_matches_exhaustive_svd() -> None:
    """A noisy edge must select the same pair as independent full design solves."""
    x = (np.arange(SAMPLE_COUNT) + PIXEL_CENTRE) / SAMPLE_COUNT
    y = np.random.default_rng(NOISE_SEED).normal(size=SAMPLE_COUNT)
    widths = range(MIN_GUTTER_PERCENT, MAX_GUTTER_PERCENT + 1)
    errors = {}
    for left, right in product(widths, repeat=2):
        first = np.maximum(0, left / PERCENT - x) ** 2
        last = np.maximum(0, x - (1 - right / PERCENT)) ** 2
        design = np.column_stack((np.ones_like(x), x, first, last))
        fit = np.linalg.lstsq(design, y, rcond=None)[0]
        errors[left, right] = np.linalg.norm(design @ fit - y)
    assert corner_widths(x, y) == pytest.approx(min(errors, key=errors.__getitem__))
    assert corner_widths(x, np.arange(SAMPLE_COUNT, dtype=float)) == (FLAT_WIDTH, FLAT_WIDTH)


def test_four_independent_corners(tmp_path: Path) -> None:
    """Flatten both boundaries and an internal line that was never part of the fit.

    :param tmp_path: Processor work directory.
    :type tmp_path: Path
    """
    x = np.arange(PAGE_WIDTH)
    place = (x - PAPER_LEFT + PIXEL_CENTRE) / PAPER_WIDTH
    top = TOP + TOP_SLOPE * place
    bottom = BOTTOM + BOTTOM_SLOPE * place
    for side, distance in enumerate((place, 1 - place)):
        top += TOP_BENDS[side] * np.maximum(0, 1 - distance * PERCENT / TOP_WIDTHS[side]) ** 2
        bottom += BOTTOM_BENDS[side] * np.maximum(0, 1 - distance * PERCENT / BOTTOM_WIDTHS[side]) ** 2
    y = np.arange(PAGE_HEIGHT)[:, None]
    paper = (x >= PAPER_LEFT) & (x < PAPER_LEFT + PAPER_WIDTH) & (y >= top) & (y <= bottom)
    for fraction in np.arange(1, RULE_INTERVALS) / RULE_INTERVALS:
        paper &= np.abs(y - (top + fraction * (bottom - top))) > RULE_RADIUS
    path = tmp_path / 'four-corners.png'
    Image.fromarray(np.where(paper, PAPER_TONE, DARK_TONE).astype(np.uint8)).save(path)
    params = {'method': DewarpMethod.PAGE_EDGES, 'independent_gutters': True}
    result = run_on(Dewarp(), path, tmp_path, params)
    assert result.review is None
    assert result.image is not None
    np.testing.assert_allclose(
        result.data[VersionData.CORNER_WIDTHS], (TOP_WIDTHS, BOTTOM_WIDTHS), atol=KNOT_ERROR_PERCENT
    )
    with Image.open(result.image) as output:
        page = np.asarray(output.convert('L'))[:, INTERIOR]
        assert np.ptp(np.argmax(page > THRESHOLD, axis=0)) <= EDGE_ERROR_PX
        assert np.ptp(np.argmax(page[::-1] > THRESHOLD, axis=0)) <= EDGE_ERROR_PX
        assert np.ptp(np.argmax(page[MIDDLE_RULE] < THRESHOLD, axis=0)) <= RULE_ERROR_PX
