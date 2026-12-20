"""Tests for the contours that keep the exact raster of the zones of the pictures."""

from itertools import product

import numpy as np

from bookreviver.domain.geometry import Regions, Zone, ZoneMode
from bookreviver.plugins.kit.picture_contours import ZONE_VALUE, trace_pictures
from bookreviver.plugins.kit.pictures import PictureZones

PAPER = 0
NEIGHBOURHOOD = 3
RIM_SIDE = 7
CENTRE = RIM_SIDE // 2
PAGE_WIDTH, PAGE_HEIGHT = 24, 19
PIXEL_CENTRE = 0.5
SCAN_SHAPE = (525, 390)
PAPER_TONE = 245
PLATE = np.s_[24:501, 18:372]
WINDOW = np.s_[86:444, 71:318]
ISLAND = np.s_[260:365, 125:263]
CAPTION_CORE = np.s_[114:239, 105:275]
ISLAND_CORE = np.s_[280:345, 145:240]
TONE_RANGE = (40, 190)
TEXTURE_SEED = 249


class TestTracePictures:
    """Tests for trace_pictures."""

    def test_all_neighbourhoods_round_trip(self) -> None:
        """Enumerate all local topologies including isolated and diagonal pixels."""
        size = (NEIGHBOURHOOD, NEIGHBOURHOOD)
        for bits in product((PAPER, ZONE_VALUE), repeat=NEIGHBOURHOOD**2):
            cells = np.asarray(bits, dtype=np.uint8).reshape(size)
            zones = trace_pictures(cells, size)
            painted = PictureZones.paint(size, Regions(zones=tuple(zones)))
            np.testing.assert_array_equal(painted, cells)

    def test_diagonal_stroke_connected_to_rim(self) -> None:
        """Painting the enclosed paper must restore the stroke crossing it."""
        cells = np.ones((RIM_SIDE, RIM_SIDE), dtype=np.uint8)
        cells[1:-1, 1:-1] = PAPER
        np.fill_diagonal(cells, ZONE_VALUE)
        cells[CENTRE + 1, CENTRE + 1] = PAPER

        zones = trace_pictures(cells, (PAGE_WIDTH, PAGE_HEIGHT))
        painted = PictureZones.paint((PAGE_HEIGHT, PAGE_WIDTH), Regions(zones=tuple(zones)))

        rows = ((np.arange(PAGE_HEIGHT) + PIXEL_CENTRE) * RIM_SIDE / PAGE_HEIGHT).astype(int)
        cols = ((np.arange(PAGE_WIDTH) + PIXEL_CENTRE) * RIM_SIDE / PAGE_WIDTH).astype(int)
        np.testing.assert_array_equal(painted, cells[np.ix_(rows, cols)])

    def test_detector_preserves_nested_picture_and_manual_override(self) -> None:
        """Keep the inner plate available for subsequent manual correction."""
        scan = np.full(SCAN_SHAPE, PAPER_TONE, dtype=np.uint8)
        rng = np.random.default_rng(TEXTURE_SEED)
        scan[PLATE] = rng.integers(*TONE_RANGE, scan[PLATE].shape, dtype=np.uint8)
        scan[WINDOW] = PAPER_TONE
        scan[ISLAND] = rng.integers(*TONE_RANGE, scan[ISLAND].shape, dtype=np.uint8)

        detector = PictureZones(scan)
        zones = detector.find(contours=True)
        assert [zone.mode for zone in zones] == [ZoneMode.ADD, ZoneMode.REMOVE, ZoneMode.ADD]

        mask = detector.mask(zones, None)
        assert not mask[CAPTION_CORE].any()
        assert mask[ISLAND_CORE].all()

        correction = Regions(zones=(Zone(points=zones[-1].points, mode=ZoneMode.REMOVE),))
        assert not detector.mask(zones, correction)[ISLAND_CORE].any()
