"""Tests for the local text classifiers that leave protected artwork out of their windows."""

import doxapy
import numpy as np
import pytest

from bookreviver.domain.step_settings import BinarizationMethod
from bookreviver.plugins.cleanup.binarize_params import MIN_WINDOW_PX
from bookreviver.plugins.cleanup.thresholds import ALGORITHMS, K_PARAM, WINDOW_PARAM, MaskedWindow
from bookreviver.plugins.kit.cv_image import WHITE

LOCAL = (BinarizationMethod.SAUVOLA, BinarizationMethod.WOLF, BinarizationMethod.NICK, BinarizationMethod.BRADLEY)
FLAT_SHAPE = (MIN_WINDOW_PX, MIN_WINDOW_PX)
UNUSED_SENSITIVITY = 0.0


class TestMaskedWindowClassify:
    """Tests for MaskedWindow.classify."""

    @pytest.mark.parametrize('method', LOCAL)
    @pytest.mark.parametrize('window', [40, 41])
    def test_masked_window_matches_cropped_doxa(self, method: BinarizationMethod, window: int) -> None:
        """Compare all edges and strip seams against the native algorithm on a separate text image.

        :param method: Local threshold algorithm.
        :type method: BinarizationMethod
        :param window: Odd or even window.
        :type window: int
        """
        gray = np.random.default_rng(14).integers(0, 256, (563, 390), dtype=np.uint8)
        k = -0.2 if method is BinarizationMethod.NICK else 0.2
        area = np.s_[25:-35, 110:340]
        text = gray[area].copy()

        reference = doxapy.Binarization(ALGORITHMS[method])
        reference.initialize(text)
        expected = np.empty_like(text)
        reference.to_binary(expected, {WINDOW_PARAM: window, K_PARAM: k})

        mask = np.ones_like(gray)
        mask[area] = 0
        actual = MaskedWindow(gray, mask, window).classify(method, k)

        assert not actual[mask != 0].any()
        np.testing.assert_array_equal(actual[area], expected == 0)

    @pytest.mark.parametrize('method', LOCAL)
    def test_irregular_plate_cannot_modify_nearby_ink(self, method: BinarizationMethod) -> None:
        """Changing only artwork never alters text, including Wolf's global normalisation.

        :param method: Local classifier.
        :type method: BinarizationMethod
        """
        y, x = np.indices((540, 360))
        mask = np.asarray((x - 180) ** 2 + (y - 220) ** 2 < 140**2, dtype=np.uint8)
        scan = np.random.default_rng(242).integers(100, 240, mask.shape, dtype=np.uint8)

        scan[mask != 0] = 0
        before = MaskedWindow(scan, mask, 31).classify(method, 0.2)
        scan[mask != 0] = 255
        after = MaskedWindow(scan, mask, 31).classify(method, 0.2)

        np.testing.assert_array_equal(before, after)

    def test_constant_background_and_unsupported_method(self) -> None:
        """Zero variance cannot define Wolf's normalisation and global methods require another classifier."""
        gray = np.full(FLAT_SHAPE, WHITE, dtype=np.uint8)
        local = MaskedWindow(gray=gray, artwork=np.zeros_like(gray), window=MIN_WINDOW_PX)

        assert not local.classify(method=BinarizationMethod.WOLF, k=UNUSED_SENSITIVITY).any()
        with pytest.raises(ValueError, match=BinarizationMethod.OTSU.value):
            local.classify(method=BinarizationMethod.OTSU, k=UNUSED_SENSITIVITY)
