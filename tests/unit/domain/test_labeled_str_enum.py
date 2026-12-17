"""Tests for ``LabeledStrEnum``, the base of the closed sets of values of the domain."""

from bookreviver.domain.stages import Stage

# Written out rather than taken from the enum, so the test pins the value stored and sent over the API
PAGE_SPLIT_VALUE: str = 'page-split'


class TestLabeledStrEnum:
    """Tests for LabeledStrEnum members."""

    def test_member_is_its_value_and_carries_label(self) -> None:
        """Verify a member compares equal to its value, parses from it and keeps its label."""
        assert (Stage.PAGE_SPLIT == PAGE_SPLIT_VALUE, Stage(PAGE_SPLIT_VALUE), Stage.PAGE_SPLIT.label) == (
            True,
            Stage.PAGE_SPLIT,
            'Page split',
        )
