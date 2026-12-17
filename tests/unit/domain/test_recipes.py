"""Tests for the recipes of the stages and their steps."""

import json
from typing import TYPE_CHECKING, Any

import pytest
from attrs import evolve
from delayed_assert import assert_expectations, expect

from bookreviver.domain.errors import InvalidParametersError, NotFoundError
from bookreviver.domain.recipes import Step, StepField
from tests.harness.builders.domain import make_recipe

if TYPE_CHECKING:
    from bookreviver.domain.recipes import Recipe

DESKEW_KEY: str = 'geometry.deskew'


class TestStep:
    """Tests for Step, which a recipe and the parameters of a job store as JSON."""

    @pytest.mark.parametrize('enabled', [True, False], ids=['on', 'off'])
    def test_step_reads_back_from_its_json(self, *, enabled: bool) -> None:
        """Verify a step, with its parameters and whether it is switched on, survives a round trip through JSON.

        :param enabled: Whether the step is on.
        :type enabled: bool
        """
        step = Step(processor_key=DESKEW_KEY, params={'max_angle': 5.0}, enabled=enabled)
        assert Step.from_map(json.loads(json.dumps(step.to_map()))) == step

    def test_step_stored_before_the_switch_existed_is_on(self) -> None:
        """Verify a recipe saved without the ``enabled`` key still runs every step, as it did when it was saved."""
        stored: dict[str, Any] = {StepField.PROCESSOR_KEY: DESKEW_KEY, StepField.PARAMS: {}}
        assert Step.from_map(stored).enabled is True

    def test_step_stored_before_the_identifier_existed_gets_one(self) -> None:
        """Verify an old object gets a new identifier."""
        stored: dict[str, Any] = {StepField.PROCESSOR_KEY: DESKEW_KEY, StepField.PARAMS: {}}
        first, second = Step.from_map(stored), Step.from_map(stored)
        assert first.step_id != second.step_id

    def test_a_step_has_no_condition(self) -> None:
        """Verify a step is stored without a condition, and one stored with a condition before is read without it."""
        step = Step(processor_key=DESKEW_KEY)
        legacy: dict[str, Any] = {**step.to_map(), 'applies_to': 'pictures'}
        expect(set(step.to_map()) == {StepField.PROCESSOR_KEY, StepField.PARAMS, StepField.ENABLED, StepField.STEP_ID})
        expect(Step.from_map(legacy) == step)
        assert_expectations()

    def test_identifier_survives_a_copy_of_the_step(self) -> None:
        """Verify a step moved or copied with ``evolve`` keeps its identifier, and a new step gets its own."""
        step = Step(processor_key=DESKEW_KEY)
        expect(evolve(step, enabled=False).step_id == step.step_id)
        expect(Step(processor_key=DESKEW_KEY).step_id != step.step_id)
        assert_expectations()

    def test_object_without_a_processor_key_is_refused(self) -> None:
        """Reject an object that names no processor, which the callers that read job parameters turn into an error."""
        with pytest.raises(KeyError):
            Step.from_map({StepField.PARAMS: {}})


class TestRecipe:
    """Tests for Recipe.

    :ivar ON: A step that is enabled.
    :ivar OFF: A step that is disabled.
    """

    ON: Step = Step(processor_key='geometry.on')
    OFF: Step = Step(processor_key='geometry.off', enabled=False)

    @staticmethod
    def recipe_of(*steps: Step) -> Recipe:
        """Build a recipe of the given steps.

        :param steps: The steps in the order they run.
        :type steps: Step
        :returns: The recipe.
        :rtype: Recipe
        """
        return evolve(make_recipe(), steps=steps)

    def test_enabled_steps_are_the_steps_that_are_on_in_their_order(self) -> None:
        """Verify the steps a run takes are the ones switched on, in the order of the recipe."""
        later = Step(processor_key='geometry.later')
        assert self.recipe_of(self.ON, self.OFF, later).enabled_steps == (self.ON, later)

    def test_steps_through_one_keep_their_index_in_the_recipe_and_leave_out_the_ones_that_are_off(self) -> None:
        """Verify the pairs of a run through a step skip a step that is off, and name the index of each in the recipe.

        The run names its last step by its identifier, and a recipe that does not hold the step runs every step that is
        on, as a run of the whole recipe does.
        """
        first, off, last = self.ON, self.OFF, Step(processor_key='geometry.on')
        recipe = self.recipe_of(first, off, last)
        expect(recipe.indexed_steps_through(None) == ((0, first), (2, last)))
        expect(recipe.indexed_steps_through(off.step_id) == ((0, first),))
        expect(recipe.indexed_steps_through(last.step_id) == ((0, first), (2, last)))
        expect(recipe.indexed_steps_through(Step(processor_key='geometry.other').step_id) == ((0, first), (2, last)))
        expect(self.recipe_of(self.OFF, self.ON).indexed_steps_through(self.OFF.step_id) == ())
        assert_expectations()

    def test_the_index_of_a_step_follows_it_when_it_moves(self) -> None:
        """Verify the index of a step is computed from where the step stands, and a step the recipe lacks has none."""
        later = Step(processor_key='geometry.later')
        expect(self.recipe_of(self.ON, later).index_of(later.step_id) == 1)
        expect(self.recipe_of(later, self.ON).index_of(later.step_id) == 0)
        expect(self.recipe_of(self.ON).index_of(later.step_id) is None)
        assert_expectations()

    def test_the_place_of_a_step_counts_the_steps_that_are_on_before_it(self) -> None:
        """Verify a step that is off, and a step the recipe does not have, have no place."""
        later = Step(processor_key='geometry.later')
        recipe = self.recipe_of(self.OFF, self.ON, later)
        expect([recipe.place_of(step.step_id) for step in recipe.steps] == [None, 0, 1])
        expect(recipe.place_of(Step(processor_key='geometry.other').step_id) is None)
        assert_expectations()

    def test_a_run_stops_short_only_when_a_step_that_is_on_is_left(self) -> None:
        """Verify a run through the last step that is on, or past it, stops nowhere, and one making no step too.

        A run through a step that is off stops at the last step that is on before it.
        """
        steps = tuple(Step(processor_key='geometry.on', enabled=index % 2 == 1) for index in range(5))
        recipe = self.recipe_of(*steps)
        through = [None, *(step.step_id for step in steps)]
        stopped = [recipe.stopped_at(step_id) for step_id in through]
        expect(stopped == [None, None, steps[1].step_id, steps[1].step_id, None, None])
        expect(recipe.stopped_at(Step(processor_key='geometry.other').step_id) is None)
        expect(
            (recipe.holds(steps[0].step_id), recipe.holds(Step(processor_key='geometry.other').step_id))
            == (True, False)
        )
        assert_expectations()


class TestRecipeChecked:
    """Tests for Recipe.checked(), the one rule a run and the freshness of a stage read a stored recipe by."""

    @pytest.mark.parametrize(
        'refusal',
        [pytest.param(NotFoundError, id='processor-gone'), pytest.param(InvalidParametersError, id='refused')],
    )
    def test_a_step_the_check_refuses_is_kept_as_stored_and_the_others_are_checked(
        self, refusal: type[Exception]
    ) -> None:
        """Verify a refused step stays as stored, while the step after it gets what the check gives.

        A processor that is gone, or that refuses the stored parameters, leaves the step for the run to report, so one
        refused step never changes the recipe of the others.

        :param refusal: The error the check raises for the first step.
        :type refusal: type[Exception]
        """
        refused, kept = (Step(processor_key=DESKEW_KEY, params={'angle': index}) for index in range(2))
        recipe = evolve(make_recipe(), steps=(refused, kept))

        def check(step: Step) -> Step:
            """Refuse the first step and give the second a filled-in parameter.

            :param step: A step of the recipe.
            :type step: Step
            :returns: The step with the parameter filled in.
            :rtype: Step
            :raises Exception: The refusal, for the first step.
            """
            if step is refused:
                raise refusal(DESKEW_KEY)
            return evolve(step, params={**step.params, 'filled': True})

        assert recipe.checked(check).steps == (refused, evolve(kept, params={'angle': 1, 'filled': True}))
