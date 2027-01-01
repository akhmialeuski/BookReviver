"""Tests for the order of the steps of a recipe: the issues a step out of its place makes, and the refusal of one."""

import pytest
from delayed_assert import assert_expectations, expect

from bookreviver.core.plugins import ProcessorCatalog
from bookreviver.domain.errors import InvalidParametersError
from bookreviver.domain.processors import OrderRuleKind
from bookreviver.domain.recipes import OrderMode, Step
from bookreviver.domain.stages import Stage
from bookreviver.services.recipe_order import RecipeOrder
from tests.harness.builders.domain import steps_of
from tests.harness.fakes.processors import (
    FIRST_KEY,
    KEPT_KEY,
    KEPT_REASON,
    OPENING_KEY,
    OPENING_REASON,
    SECOND_KEY,
    SECOND_REASON,
    STRENGTH_PARAMETER,
    THIRD_KEY,
    THIRD_REASON,
    FirstProcessor,
    KeptProcessor,
    OpeningProcessor,
    SecondProcessor,
    ThirdProcessor,
)

UNKNOWN_KEY: str = 'geometry.gone'


@pytest.fixture
def fx_order() -> RecipeOrder:
    """Build the finder over a catalogue of the processors that declare a place.

    :returns: The finder of steps that are out of their place.
    :rtype: RecipeOrder
    """
    return RecipeOrder(ProcessorCatalog([OpeningProcessor(), FirstProcessor(), SecondProcessor(), ThirdProcessor()]))


class TestIssues:
    """Tests for RecipeOrder.issues."""

    def test_steps_in_their_usual_order_make_no_issue(self, fx_order: RecipeOrder) -> None:
        """Verify a recipe that keeps every declared place is clean.

        :param fx_order: Finder over the processors of the test.
        :type fx_order: RecipeOrder
        """
        steps = steps_of(OPENING_KEY, FIRST_KEY, SECOND_KEY, THIRD_KEY)
        assert fx_order.issues(steps) == ()

    def test_a_step_before_the_one_it_usually_follows_is_an_issue_of_the_usual_kind(
        self, fx_order: RecipeOrder
    ) -> None:
        """Verify the step that declared the rule is the one named, with the reason and the step it is compared with.

        :param fx_order: Finder over the processors of the test.
        :type fx_order: RecipeOrder
        """
        steps = steps_of(SECOND_KEY, FIRST_KEY)
        (issue,) = fx_order.issues(steps)

        expect(issue.step_id == steps[0].step_id)
        expect(issue.other_step_id == steps[1].step_id)
        expect((issue.processor_key, issue.other_key) == (SECOND_KEY, FIRST_KEY))
        expect((issue.kind, issue.reason) == (OrderRuleKind.USUAL, SECOND_REASON))
        assert_expectations()

    def test_a_step_after_the_one_it_usually_precedes_is_an_issue_of_the_step_that_declared_it(
        self, fx_order: RecipeOrder
    ) -> None:
        """Verify a rule declared with ``before`` marks the step that declared it.

        :param fx_order: Finder over the processors of the test.
        :type fx_order: RecipeOrder
        """
        steps = steps_of(FIRST_KEY, OPENING_KEY)
        (issue,) = fx_order.issues(steps)
        expect((issue.step_id, issue.kind, issue.reason) == (steps[1].step_id, OrderRuleKind.USUAL, OPENING_REASON))
        assert_expectations()

    def test_a_step_before_the_one_it_requires_is_an_issue_of_the_required_kind(self, fx_order: RecipeOrder) -> None:
        """Verify a rule declared with ``requires_after`` is of the required kind.

        :param fx_order: Finder over the processors of the test.
        :type fx_order: RecipeOrder
        """
        (issue,) = fx_order.issues(steps_of(THIRD_KEY, SECOND_KEY))
        assert (issue.kind, issue.reason) == (OrderRuleKind.REQUIRED, THIRD_REASON)

    def test_a_step_that_is_off_counts_by_its_place_too(self, fx_order: RecipeOrder) -> None:
        """Verify the order does not depend on the switch, so switching a step on never makes a place wrong.

        :param fx_order: Finder over the processors of the test.
        :type fx_order: RecipeOrder
        """
        assert len(fx_order.issues(steps_of(SECOND_KEY, FIRST_KEY, enabled=False))) == 1

    def test_a_rule_whose_other_processor_is_not_in_the_recipe_is_not_broken(self, fx_order: RecipeOrder) -> None:
        """Verify a step that stands alone, or beside a processor it names no rule for, is in place.

        :param fx_order: Finder over the processors of the test.
        :type fx_order: RecipeOrder
        """
        assert fx_order.issues(steps_of(THIRD_KEY, FIRST_KEY)) == ()

    def test_a_processor_the_catalogue_does_not_offer_has_no_rules(self, fx_order: RecipeOrder) -> None:
        """Verify a step of a processor that was removed from the application is passed over.

        :param fx_order: Finder over the processors of the test.
        :type fx_order: RecipeOrder
        """
        issues = fx_order.issues(steps_of(UNKNOWN_KEY, SECOND_KEY, UNKNOWN_KEY, FIRST_KEY))
        assert [issue.processor_key for issue in issues] == [SECOND_KEY]

    def test_two_steps_of_one_processor_name_the_first_step_that_breaks_the_rule(self, fx_order: RecipeOrder) -> None:
        """Verify a recipe that holds a processor twice is checked against each of its steps.

        :param fx_order: Finder over the processors of the test.
        :type fx_order: RecipeOrder
        """
        steps = steps_of(FIRST_KEY, SECOND_KEY, FIRST_KEY, FIRST_KEY)
        (issue,) = fx_order.issues(steps)
        expect(issue.step_id == steps[1].step_id)
        expect(issue.other_step_id == steps[2].step_id)
        assert_expectations()

    def test_two_steps_of_the_processor_that_declared_the_rule_are_each_checked(self, fx_order: RecipeOrder) -> None:
        """Verify the second of two steps of the same processor is marked when it alone stands too early.

        :param fx_order: Finder over the processors of the test.
        :type fx_order: RecipeOrder
        """
        steps = steps_of(FIRST_KEY, SECOND_KEY, SECOND_KEY)
        assert fx_order.issues(steps) == ()
        late = steps_of(SECOND_KEY, FIRST_KEY, SECOND_KEY)
        assert [issue.step_id for issue in fx_order.issues(late)] == [late[0].step_id]


@pytest.fixture
def fx_kept() -> RecipeOrder:
    """Build the finder over a catalogue that holds a processor every Geometry recipe keeps a step of.

    :returns: The finder of steps that are out of their place or missing.
    :rtype: RecipeOrder
    """
    return RecipeOrder(ProcessorCatalog([FirstProcessor(), KeptProcessor()]))


class TestMissing:
    """Tests for RecipeOrder.missing."""

    @pytest.mark.parametrize(
        ('steps', 'missing'),
        [
            pytest.param([Step(processor_key=FIRST_KEY), Step(processor_key=KEPT_KEY)], [], id='kept'),
            pytest.param([Step(processor_key=FIRST_KEY)], [KEPT_KEY], id='left-out'),
            pytest.param(
                [Step(processor_key=FIRST_KEY), Step(processor_key=KEPT_KEY, enabled=False)], [KEPT_KEY], id='off'
            ),
        ],
    )
    def test_a_recipe_without_a_switched_on_step_of_a_kept_processor_misses_it(
        self, fx_kept: RecipeOrder, steps: list[Step], missing: list[str]
    ) -> None:
        """Verify a step that is left out or switched off is missing, with the reason of its processor.

        :param fx_kept: Finder over a catalogue with a kept processor.
        :type fx_kept: RecipeOrder
        :param steps: The steps of the recipe.
        :type steps: list[Step]
        :param missing: Keys of the processors that should be missing.
        :type missing: list[str]
        """
        found = fx_kept.missing(Stage.GEOMETRY, steps)
        expect([step.processor_key for step in found] == missing)
        expect(all(step.reason == KEPT_REASON for step in found))
        assert_expectations()

    def test_a_recipe_of_another_stage_misses_nothing(self, fx_kept: RecipeOrder) -> None:
        """Verify the rule of a Geometry processor does not reach the recipes of other stages.

        :param fx_kept: Finder over a catalogue with a kept processor.
        :type fx_kept: RecipeOrder
        """
        assert fx_kept.missing(Stage.CLEANUP, [Step(processor_key=FIRST_KEY)]) == ()


class TestEnforce:
    """Tests for RecipeOrder.enforce."""

    def test_a_required_place_is_refused_in_the_usual_order_with_the_reason(self, fx_order: RecipeOrder) -> None:
        """Verify the refusal carries the reason of the rule.

        :param fx_order: Finder over the processors of the test.
        :type fx_order: RecipeOrder
        """
        with pytest.raises(InvalidParametersError, match=THIRD_REASON):
            fx_order.enforce(Stage.GEOMETRY, steps_of(THIRD_KEY, SECOND_KEY), OrderMode.USUAL)

    def test_a_required_place_is_allowed_in_the_free_order(self, fx_order: RecipeOrder) -> None:
        """Verify the free order lets the step stand, the issue staying for the interface to warn of.

        :param fx_order: Finder over the processors of the test.
        :type fx_order: RecipeOrder
        """
        steps = steps_of(THIRD_KEY, SECOND_KEY)
        fx_order.enforce(Stage.GEOMETRY, steps, OrderMode.FREE)
        assert [issue.kind for issue in fx_order.issues(steps)] == [OrderRuleKind.REQUIRED]

    def test_a_step_off_its_usual_place_is_never_refused(self, fx_order: RecipeOrder) -> None:
        """Verify a place that is only the usual one is allowed in the usual order.

        :param fx_order: Finder over the processors of the test.
        :type fx_order: RecipeOrder
        """
        fx_order.enforce(Stage.GEOMETRY, steps_of(SECOND_KEY, FIRST_KEY), OrderMode.USUAL)

    def test_the_refusal_names_each_reason_once(self, fx_order: RecipeOrder) -> None:
        """Verify two steps that break the same rule do not repeat its reason.

        :param fx_order: Finder over the processors of the test.
        :type fx_order: RecipeOrder
        """
        with pytest.raises(InvalidParametersError) as refused:
            fx_order.enforce(Stage.GEOMETRY, steps_of(THIRD_KEY, THIRD_KEY, SECOND_KEY), OrderMode.USUAL)
        assert str(refused.value) == THIRD_REASON

    def test_a_missing_kept_step_is_refused_in_the_usual_order_only(self, fx_kept: RecipeOrder) -> None:
        """Verify the refusal carries the reason of the processor, and the free order lets the recipe be.

        :param fx_kept: Finder over a catalogue with a kept processor.
        :type fx_kept: RecipeOrder
        """
        steps = steps_of(FIRST_KEY)
        with pytest.raises(InvalidParametersError, match=KEPT_REASON):
            fx_kept.enforce(Stage.GEOMETRY, steps, OrderMode.USUAL)
        fx_kept.enforce(Stage.GEOMETRY, steps, OrderMode.FREE)


class TestEnforceChange:
    """Tests for RecipeOrder.enforce_change, which refuses only what a change of the steps breaks anew."""

    def test_a_change_that_breaks_a_required_place_is_refused_in_the_usual_order(self, fx_order: RecipeOrder) -> None:
        """Verify a step given a processor that must stand after a later step is refused, and let be in the free order.

        :param fx_order: Finder over the processors of the test.
        :type fx_order: RecipeOrder
        """
        before = steps_of(FIRST_KEY, SECOND_KEY)
        after = [Step(processor_key=THIRD_KEY, step_id=before[0].step_id), before[1]]
        with pytest.raises(InvalidParametersError, match=THIRD_REASON):
            fx_order.enforce_change(Stage.GEOMETRY, before, after, OrderMode.USUAL)
        fx_order.enforce_change(Stage.GEOMETRY, before, after, OrderMode.FREE)

    def test_a_required_place_the_steps_broke_before_the_change_is_not_refused(self, fx_order: RecipeOrder) -> None:
        """Verify a recipe saved in the free order can still be changed in the usual one where the change breaks nothing.

        :param fx_order: Finder over the processors of the test.
        :type fx_order: RecipeOrder
        """
        before = steps_of(THIRD_KEY, SECOND_KEY, FIRST_KEY)
        after = [*before[:2], Step(processor_key=OPENING_KEY, step_id=before[2].step_id)]
        fx_order.enforce_change(Stage.GEOMETRY, before, after, OrderMode.USUAL)

    def test_a_change_that_drops_the_kept_step_is_refused_in_the_usual_order(self, fx_kept: RecipeOrder) -> None:
        """Verify giving the kept step another type is refused with its reason, and let be in the free order.

        :param fx_kept: Finder over a catalogue with a kept processor.
        :type fx_kept: RecipeOrder
        """
        before = steps_of(FIRST_KEY, KEPT_KEY)
        after = [before[0], Step(processor_key=FIRST_KEY, step_id=before[1].step_id)]
        with pytest.raises(InvalidParametersError, match=KEPT_REASON):
            fx_kept.enforce_change(Stage.GEOMETRY, before, after, OrderMode.USUAL)
        fx_kept.enforce_change(Stage.GEOMETRY, before, after, OrderMode.FREE)

    def test_a_kept_step_the_recipe_went_without_before_the_change_is_not_refused(self, fx_kept: RecipeOrder) -> None:
        """Verify a recipe saved in the free order without the kept step can still be changed in the usual one.

        :param fx_kept: Finder over a catalogue with a kept processor.
        :type fx_kept: RecipeOrder
        """
        before = steps_of(FIRST_KEY, FIRST_KEY)
        after = [before[0], Step(processor_key=FIRST_KEY, step_id=before[1].step_id, params={STRENGTH_PARAMETER: 2})]
        fx_kept.enforce_change(Stage.GEOMETRY, before, after, OrderMode.USUAL)
