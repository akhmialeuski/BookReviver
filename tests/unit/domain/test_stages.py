"""Tests for the stages of the processing of a book and their order."""

from bookreviver.domain.stages import Stage


class TestStage:
    """Tests for the order of the Stage members."""

    def test_page_order_follows_page_split(self) -> None:
        """Verify the page order stage runs right after the split and before every stage that works on pages."""
        stages = list(Stage)
        assert stages[stages.index(Stage.PAGE_SPLIT) + 1] is Stage.PAGE_ORDER

    def test_earlier_stages_come_nearest_first_and_leave_out_the_stage_itself(self) -> None:
        """Verify the stages a stage looks for its input in are the ones before it, the nearest one first."""
        assert (Stage.CLEANUP.earlier, Stage.IMPORT.earlier) == (
            (Stage.BACKGROUND, Stage.LAYOUT, Stage.GEOMETRY, Stage.PAGE_ORDER, Stage.PAGE_SPLIT, Stage.IMPORT),
            (),
        )

    def test_the_page_is_made_black_and_white_after_its_regions_and_its_paper(self) -> None:
        """Verify Cleanup reads what Layout and Background made, so it thresholds evened paper with known pictures."""
        stages = list(Stage)
        image = stages[stages.index(Stage.GEOMETRY) : stages.index(Stage.CLEANUP) + 1]
        assert image == [Stage.GEOMETRY, Stage.LAYOUT, Stage.BACKGROUND, Stage.CLEANUP]
