"""Tests for the stages the built-in processors read, as their specs name them, and the order of the stages they allow.

The specs are read through the entry points as the application reads them, so a rule that names a stage the step
cannot read is found here.
"""

from typing import TYPE_CHECKING
from unittest.mock import create_autospec

import pytest
from attrs import evolve
from delayed_assert import assert_expectations, expect

from bookreviver.domain.processors import OrderRuleKind
from bookreviver.domain.recipes import Step
from bookreviver.domain.stages import Stage, StageOrder
from bookreviver.domain.step_settings import OutputMode
from bookreviver.services.recipes import RecipeBook
from bookreviver.services.stage_order import StageOrdering
from tests.harness.builders.domain import make_recipe

if TYPE_CHECKING:
    from bookreviver.app.plugins import EntryPointCatalog
    from bookreviver.domain.metadata import MetadataMap
    from bookreviver.domain.recipes import Recipe

BINARIZE_KEY: str = 'cleanup.binarize'
PAPER_KEY: str = 'background.paper'
MODE: str = 'mode'
LAYOUT_PICTURES: str = 'use_layout_pictures'
# An output the binarization does not offer, as a recipe saved by an older release may hold
UNKNOWN: str = 'sepia'
CLEANUP_BEFORE_LAYOUT: StageOrder = StageOrder((Stage.CLEANUP, Stage.LAYOUT, Stage.BACKGROUND))
BACKGROUND_FIRST: StageOrder = StageOrder((Stage.BACKGROUND, Stage.LAYOUT, Stage.CLEANUP))


def recipe_of(stage: Stage, key: str, params: MetadataMap, *, enabled: bool = True) -> Recipe:
    """Build a recipe of a stage with one step of a processor.

    :param stage: The stage of the recipe.
    :type stage: Stage
    :param key: Key of the processor of the step.
    :type key: str
    :param params: Parameters of the step, which the defaults of the processor fill out.
    :type params: MetadataMap
    :param enabled: Whether the step is switched on.
    :type enabled: bool
    :returns: The recipe.
    :rtype: Recipe
    """
    return evolve(make_recipe(stage=stage), steps=(Step(processor_key=key, params=params, enabled=enabled),))


class TestStageRules:
    """Tests for the stages the specs of the built-in processors name."""

    def test_every_rule_names_a_movable_stage_other_than_its_own_with_a_reason(
        self, fx_processors: EntryPointCatalog
    ) -> None:
        """Verify a rule is of a step of a movable stage, names another movable stage, and gives a sentence.

        :param fx_processors: The catalogue of the built-in processors.
        :type fx_processors: EntryPointCatalog
        """
        movable = set(Stage.movable())
        rules = [
            (spec, rule) for spec in fx_processors.specs() for rule in (*spec.after_stages, *spec.requires_after_stages)
        ]
        expect(bool(rules))
        expect(all(spec.stage in movable and rule.stage in movable - {spec.stage} for spec, rule in rules))
        expect(all(rule.reason.endswith('.') and '_' not in rule.reason for _, rule in rules))
        assert_expectations()

    def test_the_default_order_keeps_every_rule(self, fx_processors: EntryPointCatalog) -> None:
        """Verify the order a book starts with puts every stage a step reads before it.

        :param fx_processors: The catalogue of the built-in processors.
        :type fx_processors: EntryPointCatalog
        """
        order = StageOrder()
        assert all(
            order.position(rule.stage) < order.position(spec.stage)
            for spec in fx_processors.specs()
            for rule in (*spec.after_stages, *spec.requires_after_stages)
        )


@pytest.fixture
def fx_ordering(fx_processors: EntryPointCatalog) -> StageOrdering:
    """Build the order of the stages over the built-in processors, judging the recipes a test gives it.

    :param fx_processors: The catalogue of the built-in processors.
    :type fx_processors: EntryPointCatalog
    :returns: The service, whose recipes of the books are never asked for here.
    :rtype: StageOrdering
    """
    return StageOrdering(processors=fx_processors, recipes=create_autospec(RecipeBook, instance=True))


class TestStageOrdering:
    """Tests for the issues an order of the stages has with the steps of the recipes."""

    def test_mixed_binarization_with_the_pictures_of_layout_cannot_stand_before_layout(
        self, fx_ordering: StageOrdering
    ) -> None:
        """Verify Cleanup before Layout breaks the required rule of a mixed page that takes the pictures of Layout.

        :param fx_ordering: The order of the stages over the built-in processors.
        :type fx_ordering: StageOrdering
        """
        recipes = [recipe_of(Stage.CLEANUP, BINARIZE_KEY, {MODE: OutputMode.MIXED.value})]
        issues = fx_ordering.issues(CLEANUP_BEFORE_LAYOUT, recipes)
        found = {(issue.kind, issue.other_stage) for issue in issues}
        expect(found == {(OrderRuleKind.REQUIRED, Stage.LAYOUT), (OrderRuleKind.USUAL, Stage.BACKGROUND)})
        expect(all(issue.stage is Stage.CLEANUP and issue.processor_key == BINARIZE_KEY for issue in issues))
        assert_expectations()

    @pytest.mark.parametrize(
        'params',
        [
            pytest.param({MODE: OutputMode.BW.value}, id='black-and-white'),
            pytest.param({MODE: OutputMode.MIXED.value, LAYOUT_PICTURES: False}, id='mixed-finding-its-own-pictures'),
        ],
    )
    def test_binarization_that_does_not_take_the_pictures_of_layout_is_only_warned_of(
        self, fx_ordering: StageOrdering, params: MetadataMap
    ) -> None:
        """Verify a step whose parameters do not read Layout keeps only the usual rule of Background.

        :param fx_ordering: The order of the stages over the built-in processors.
        :type fx_ordering: StageOrdering
        :param params: Parameters of the binarization under which it reads nothing of Layout.
        :type params: MetadataMap
        """
        recipes = [recipe_of(Stage.CLEANUP, BINARIZE_KEY, params)]
        issues = fx_ordering.issues(CLEANUP_BEFORE_LAYOUT, recipes)
        assert [(issue.kind, issue.other_stage) for issue in issues] == [(OrderRuleKind.USUAL, Stage.BACKGROUND)]

    def test_background_before_layout_is_a_warning_of_the_paper_step(self, fx_ordering: StageOrdering) -> None:
        """Verify the paper step that usually keeps the blocks of Layout is marked when Background comes first.

        :param fx_ordering: The order of the stages over the built-in processors.
        :type fx_ordering: StageOrdering
        """
        recipes = [recipe_of(Stage.BACKGROUND, PAPER_KEY, {})]
        issues = fx_ordering.issues(BACKGROUND_FIRST, recipes)
        assert [(issue.processor_key, issue.kind, issue.other_stage) for issue in issues] == [
            (PAPER_KEY, OrderRuleKind.USUAL, Stage.LAYOUT)
        ]

    def test_a_step_off_unknown_or_refused_has_no_rules_and_one_rule_of_many_recipes_counts_once(
        self, fx_ordering: StageOrdering
    ) -> None:
        """Verify a step that is off, unknown or whose parameters are refused has no rules, and one rule counts once.

        :param fx_ordering: The order of the stages over the built-in processors.
        :type fx_ordering: StageOrdering
        """
        mixed = {MODE: OutputMode.MIXED.value}

        off = fx_ordering.issues(CLEANUP_BEFORE_LAYOUT, [recipe_of(Stage.CLEANUP, BINARIZE_KEY, mixed, enabled=False)])
        unknown = fx_ordering.issues(CLEANUP_BEFORE_LAYOUT, [recipe_of(Stage.CLEANUP, 'cleanup.none', {})])
        refused = fx_ordering.issues(CLEANUP_BEFORE_LAYOUT, [recipe_of(Stage.CLEANUP, BINARIZE_KEY, {MODE: UNKNOWN})])
        twice = fx_ordering.issues(CLEANUP_BEFORE_LAYOUT, [recipe_of(Stage.CLEANUP, BINARIZE_KEY, mixed)] * 2)

        expect((off, unknown, refused) == ((), (), ()))
        expect(
            len(twice)
            == len(fx_ordering.issues(CLEANUP_BEFORE_LAYOUT, [recipe_of(Stage.CLEANUP, BINARIZE_KEY, mixed)]))
            == 2
        )
        assert_expectations()
