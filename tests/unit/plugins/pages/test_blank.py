"""Tests for the spec and the parameters of the pages.blank processor, which draw no leaf."""

from typing import TYPE_CHECKING

import pytest

from bookreviver.domain.errors import InvalidParametersError
from bookreviver.domain.step_settings import PaperFill
from bookreviver.plugins.pages.blank import BlankPage
from tests.harness.builders.domain import PAGES_BLANK

if TYPE_CHECKING:
    from bookreviver.domain.metadata import MetadataMap


class TestBlankPageSpec:
    """Tests for the spec and the parameters of BlankPage."""

    @pytest.mark.parametrize(
        'raw',
        [
            {},
            {'width_px': 10},
            {'width_px': 0, 'height_px': 10},
            {'width_px': 10, 'height_px': 10, 'dpi': -1},
            {'width_px': 1, 'height_px': 1, 'x': 1},
        ],
        ids=['empty', 'no-height', 'zero-width', 'negative-dpi', 'unknown'],
    )
    def test_parameters_that_do_not_fit_the_schema_are_rejected(self, raw: MetadataMap) -> None:
        """Reject parameters that miss a size, hold an impossible one or name a parameter the leaf does not have.

        :param raw: Parameters under test.
        :type raw: MetadataMap
        """
        with pytest.raises(InvalidParametersError, match=r'pages\.blank'):
            BlankPage().validate_params(raw)

    def test_spec_carries_the_json_schema_of_the_parameters(self) -> None:
        """Verify the interface can draw the form from the spec."""
        schema = BlankPage.spec.parameters
        assert set(schema['properties']) == {'width_px', 'height_px', 'dpi', 'fill', 'paper_from'}

    def test_a_leaf_is_white_unless_the_fill_says_otherwise(self) -> None:
        """Verify the fill is white by default, so the parameters of a leaf made before it existed still fit."""
        params = BlankPage().validate_params({'width_px': 10, 'height_px': 10})
        assert params['fill'] == PaperFill.WHITE

    def test_the_version_the_leaves_are_stored_with_is_the_version_the_catalogue_has(self) -> None:
        """Verify a leaf made by this processor is not taken for the result of an outdated one when the book opens."""
        assert BlankPage.spec.version == PAGES_BLANK.version
