"""Tests for how Text size reads the steps of a profile file written while Margins held the type of the page."""

from collections.abc import Sequence

import pytest

from bookreviver.domain.recipes import ProfileFileVersion, Step
from bookreviver.domain.text_scale import TypeMethod, TypeParam
from bookreviver.plugins.geometry.normalize import NORMALIZE_KEY
from bookreviver.plugins.geometry.text_size import TEXT_SIZE_KEY
from bookreviver.plugins.geometry.text_size_file import steps_of_file

CROP_KEY: str = 'geometry.crop'
FILL: str = 'fill'
WHITE: str = 'white'
SOURCE_DPI: str = 'source_dpi'
LETTER_HEIGHT_PX: float = 24.0
BOOK_DPI: float = 400.0
LETTER: str = 'letter'
OLD_TYPE: dict[str, object] = {
    TypeParam.LETTER_HEIGHT: LETTER_HEIGHT_PX,
    TypeParam.KEEP_TYPE: True,
    TypeParam.BOOK_DPI: BOOK_DPI,
}


type StepRead = tuple[str, dict[str, object], bool]


def _read(steps: Sequence[Step], version: ProfileFileVersion = ProfileFileVersion.V2) -> list[StepRead]:
    """Read the steps of a file and give each as its key, its parameters and its switch.

    :param steps: The steps of the file.
    :type steps: Sequence[Step]
    :param version: Version of the format of the file.
    :type version: ProfileFileVersion
    :returns: What each step of the result holds, in order.
    :rtype: list[StepRead]
    """
    return [
        (step.processor_key, dict(step.params), step.enabled) for step in steps_of_file(TEXT_SIZE_KEY, steps, version)
    ]


class TestStepsOfFile:
    """Tests for steps_of_file."""

    def test_a_file_without_text_size_gets_one_that_measures_by_the_lines(self) -> None:
        """Verify the type of Margins goes to a new Text size step right before it, which is on as Margins is."""
        steps = [
            Step(processor_key=CROP_KEY),
            Step(processor_key=NORMALIZE_KEY, params={**OLD_TYPE, FILL: WHITE}, enabled=False),
        ]

        assert _read(steps) == [
            (CROP_KEY, {}, True),
            (TEXT_SIZE_KEY, {TypeParam.METHOD: TypeMethod.LINES, **OLD_TYPE}, False),
            (NORMALIZE_KEY, {FILL: WHITE}, False),
        ]

    def test_the_type_joins_the_text_size_step_of_the_file_right_before_margins(self) -> None:
        """Verify a Text size step that stood elsewhere takes the type, keeps its method and moves before Margins."""
        steps = [
            Step(processor_key=TEXT_SIZE_KEY, params={TypeParam.METHOD: TypeMethod.LETTERS, LETTER: 'н'}),
            Step(processor_key=CROP_KEY),
            Step(processor_key=NORMALIZE_KEY, params=OLD_TYPE),
        ]

        assert _read(steps) == [
            (CROP_KEY, {}, True),
            (TEXT_SIZE_KEY, {TypeParam.METHOD: TypeMethod.LETTERS, LETTER: 'н', **OLD_TYPE}, True),
            (NORMALIZE_KEY, {}, True),
        ]

    @pytest.mark.parametrize('margins_on', [pytest.param(True, id='margins-on'), pytest.param(False, id='margins-off')])
    def test_a_text_size_step_that_was_off_measures_by_the_lines_and_runs_where_margins_ran(
        self, *, margins_on: bool
    ) -> None:
        """Verify a step that was off loses the settings it measured by before, and is turned on only beside Margins on.

        :param margins_on: Whether the Margins step of the file runs.
        :type margins_on: bool
        """
        steps = [
            Step(processor_key=TEXT_SIZE_KEY, params={SOURCE_DPI: 150, LETTER: 'н'}, enabled=False),
            Step(processor_key=NORMALIZE_KEY, params=OLD_TYPE, enabled=margins_on),
        ]

        assert _read(steps) == [
            (TEXT_SIZE_KEY, {LETTER: 'н', **OLD_TYPE, TypeParam.METHOD: TypeMethod.LINES}, margins_on),
            (NORMALIZE_KEY, {}, margins_on),
        ]

    @pytest.mark.parametrize(
        ('version', 'keys'),
        [
            pytest.param(ProfileFileVersion.V3, (CROP_KEY, NORMALIZE_KEY), id='the-current-format'),
            pytest.param(ProfileFileVersion.V2, (CROP_KEY,), id='a-file-without-margins'),
        ],
    )
    def test_the_steps_are_left_as_they_came(self, version: ProfileFileVersion, keys: tuple[str, ...]) -> None:
        """Verify a file of the current format, or one without Margins, keeps its steps.

        :param version: Version of the format of the file.
        :type version: ProfileFileVersion
        :param keys: Processors of the steps of the file.
        :type keys: tuple[str, ...]
        """
        steps = [Step(processor_key=key, params=OLD_TYPE if key == NORMALIZE_KEY else {}) for key in keys]

        assert steps_of_file(TEXT_SIZE_KEY, steps, version) == steps
