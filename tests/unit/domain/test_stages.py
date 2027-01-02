"""Tests for the stages of the processing of a book and their order."""

import pytest
from delayed_assert import assert_expectations, expect

from bookreviver.domain.stages import Stage, StageOrder


class TestStage:
    """Tests for the order of the Stage members."""

    def test_page_order_follows_page_split(self) -> None:
        """Verify the page order stage runs right after the split and before every stage that works on pages."""
        stages = list(Stage)
        assert stages[stages.index(Stage.PAGE_SPLIT) + 1] is Stage.PAGE_ORDER

    def test_the_page_is_made_black_and_white_after_its_regions_and_its_paper(self) -> None:
        """Verify Cleanup reads what Layout and Background made, so it thresholds evened paper with known pictures."""
        stages = list(Stage)
        image = stages[stages.index(Stage.GEOMETRY) : stages.index(Stage.CLEANUP) + 1]
        assert image == [Stage.GEOMETRY, Stage.LAYOUT, Stage.BACKGROUND, Stage.CLEANUP]


class TestStageOrder:
    """Tests for the order a book puts its stages in."""

    def test_the_default_order_is_the_order_of_the_pipeline(self) -> None:
        """Verify a book that keeps no order of its own takes the stages in the order they are declared."""
        assert StageOrder().stages == tuple(Stage)

    def test_earlier_stages_come_nearest_first_and_leave_out_the_stage_itself(self) -> None:
        """Verify the stages a stage looks for its input in are the ones before it, the nearest one first."""
        order = StageOrder()
        assert (order.earlier(Stage.CLEANUP), order.earlier(Stage.IMPORT)) == (
            (Stage.BACKGROUND, Stage.LAYOUT, Stage.GEOMETRY, Stage.PAGE_ORDER, Stage.PAGE_SPLIT, Stage.IMPORT),
            (),
        )

    def test_a_moved_stage_reads_the_stage_the_book_puts_before_it(self) -> None:
        """Verify Background before Layout reads Geometry, Layout reads Background, and the text reads Cleanup."""
        order = StageOrder((Stage.BACKGROUND, Stage.LAYOUT, Stage.CLEANUP))
        expect(
            order.stages[order.position(Stage.GEOMETRY) :][:4]
            == (Stage.GEOMETRY, Stage.BACKGROUND, Stage.LAYOUT, Stage.CLEANUP)
        )
        expect(order.earlier(Stage.BACKGROUND)[0] is Stage.GEOMETRY)
        expect(order.earlier(Stage.LAYOUT)[0] is Stage.BACKGROUND)
        expect(order.earlier(Stage.RECOGNITION)[0] is Stage.CLEANUP)
        assert_expectations()

    @pytest.mark.parametrize(
        'image',
        [
            pytest.param((Stage.LAYOUT, Stage.CLEANUP), id='a-stage-left-out'),
            pytest.param((Stage.LAYOUT, Stage.LAYOUT, Stage.CLEANUP), id='a-stage-twice'),
            pytest.param((Stage.GEOMETRY, Stage.LAYOUT, Stage.BACKGROUND, Stage.CLEANUP), id='geometry-moved'),
            pytest.param((Stage.LAYOUT, Stage.BACKGROUND, Stage.RECOGNITION), id='a-text-stage'),
        ],
    )
    def test_an_order_that_is_not_the_movable_stages_each_once_is_refused(self, image: tuple[Stage, ...]) -> None:
        """Verify an order names Layout, Background and Cleanup each once and no stage that cannot move.

        :param image: The stages of the refused order.
        :type image: tuple[Stage, ...]
        """
        with pytest.raises(ValueError, match='names each of'):
            StageOrder(image)
