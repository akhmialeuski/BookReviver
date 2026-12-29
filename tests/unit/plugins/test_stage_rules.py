"""Tests for the stages the built-in processors read, as their specs name them, and the order of the stages they allow.

The specs are read through the entry points as the application reads them, so a rule that names a stage the step
cannot read is found here.
"""

from typing import TYPE_CHECKING
from unittest.mock import create_autospec

import pytest
from attrs import evolve
from delayed_assert import assert_expectations, expect

from bookreviver.domain.pages import RecipeKind
from bookreviver.domain.processors import OrderRuleKind
from bookreviver.domain.recipes import Step
from bookreviver.domain.stages import Stage, StageOrder
from bookreviver.domain.step_settings import OutputMode
from bookreviver.plugins.cleanup.binarize import GUARD_READS_LAYOUT, OTHER_RESOLUTION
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
LAYOUT_LAST: StageOrder = StageOrder((Stage.BACKGROUND, Stage.CLEANUP, Stage.LAYOUT))
OUTPUT_DPI: str = 'output_dpi'
# A resolution of the output above that of the scans, which makes the page larger
LARGER_DPI: int = 600


def recipe_of(
    stage: Stage, key: str, params: MetadataMap, *, enabled: bool = True, kind: RecipeKind = RecipeKind.TEXT
) -> Recipe:
    """Build a recipe of a stage with one step of a processor.

    :param stage: The stage of the recipe.
    :type stage: Stage
    :param key: Key of the processor of the step.
    :type key: str
    :param params: Parameters of the step, which the defaults of the processor fill out.
    :type params: MetadataMap
    :param enabled: Whether the step is switched on.
    :type enabled: bool
    :param kind: The kind of page the recipe is for.
    :type kind: RecipeKind
    :returns: The recipe.
    :rtype: Recipe
    """
    recipe = evolve(make_recipe(stage=stage), kind=kind)
    return evolve(recipe, steps=(Step(processor_key=key, params=params, enabled=enabled),))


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

    @pytest.mark.parametrize(
        ('params', 'guarded'),
        [
            pytest.param({'suppress_showthrough': True}, True, id='show-through-removed'),
            pytest.param({'stain_strength': 0.5}, True, id='stains-removed'),
            pytest.param({'suppress_showthrough': True, 'guard_text': False}, False, id='guard-off'),
            pytest.param({}, False, id='nothing-removed'),
        ],
    )
    def test_the_text_guard_reads_layout_while_it_can_take_ink_away(
        self, fx_ordering: StageOrdering, params: MetadataMap, *, guarded: bool
    ) -> None:
        """Verify Layout after Cleanup is a warning of the text guard exactly while stains or show-through are removed.

        :param fx_ordering: The order of the stages over the built-in processors.
        :type fx_ordering: StageOrdering
        :param params: Parameters of a black and white binarization.
        :type params: MetadataMap
        :param guarded: Whether the guard reads the blocks of Layout under them.
        :type guarded: bool
        """
        recipes = [recipe_of(Stage.CLEANUP, BINARIZE_KEY, {MODE: OutputMode.BW.value, **params})]

        issues = fx_ordering.issues(LAYOUT_LAST, recipes)

        found = [(issue.kind, issue.other_stage, issue.reason) for issue in issues]
        assert found == ([(OrderRuleKind.USUAL, Stage.LAYOUT, GUARD_READS_LAYOUT)] if guarded else [])

    @pytest.mark.parametrize(
        ('mode', 'dpi', 'refused'),
        [
            pytest.param(OutputMode.BW, LARGER_DPI, True, id='black-and-white-enlarged'),
            pytest.param(OutputMode.MIXED, LARGER_DPI, True, id='mixed-enlarged'),
            pytest.param(OutputMode.GRAY, LARGER_DPI, False, id='gray-keeps-its-size'),
            pytest.param(OutputMode.BW, 0, False, id='resolution-kept'),
        ],
    )
    def test_a_page_made_larger_cannot_stand_before_the_stages_drawn_on_by_hand(
        self, fx_ordering: StageOrdering, mode: OutputMode, dpi: int, *, refused: bool
    ) -> None:
        """Verify Cleanup that changes the size of the page is refused before Layout and Background, and only then.

        :param fx_ordering: The order of the stages over the built-in processors.
        :type fx_ordering: StageOrdering
        :param mode: The output of the binarization.
        :type mode: OutputMode
        :param dpi: The resolution of the output, 0 to keep that of the scan.
        :type dpi: int
        :param refused: Whether the order is refused for the size of the page.
        :type refused: bool
        """
        params = {MODE: mode.value, OUTPUT_DPI: dpi, LAYOUT_PICTURES: False}
        recipes = [recipe_of(Stage.CLEANUP, BINARIZE_KEY, params)]

        issues = fx_ordering.issues(CLEANUP_BEFORE_LAYOUT, recipes)

        resized = {issue.other_stage for issue in issues if issue.reason == OTHER_RESOLUTION}
        expect(resized == ({Stage.LAYOUT, Stage.BACKGROUND} if refused else set()))
        expect(all(issue.kind is OrderRuleKind.REQUIRED for issue in issues if issue.reason == OTHER_RESOLUTION))
        assert_expectations()

    def test_an_issue_names_the_kinds_of_page_whose_recipes_break_the_rule(self, fx_ordering: StageOrdering) -> None:
        """Verify one issue of two recipes names both kinds, in the order they are declared, and its text leads with them.

        :param fx_ordering: The order of the stages over the built-in processors.
        :type fx_ordering: StageOrdering
        """
        mixed = {MODE: OutputMode.MIXED.value}
        recipes = [
            recipe_of(Stage.CLEANUP, BINARIZE_KEY, mixed, kind=RecipeKind.BLANK),
            recipe_of(Stage.CLEANUP, BINARIZE_KEY, {MODE: OutputMode.BW.value}, kind=RecipeKind.COLOR_PICTURE),
            recipe_of(Stage.CLEANUP, BINARIZE_KEY, mixed, kind=RecipeKind.TEXT),
        ]

        issues = {issue.kind: issue for issue in fx_ordering.issues(CLEANUP_BEFORE_LAYOUT, recipes)}

        required = issues[OrderRuleKind.REQUIRED]
        expect(required.kinds == (RecipeKind.TEXT, RecipeKind.BLANK))
        expect(required.text == f'Text, Blank page: {required.reason}')
        expect(issues[OrderRuleKind.USUAL].kinds == (RecipeKind.TEXT, RecipeKind.COLOR_PICTURE, RecipeKind.BLANK))
        assert_expectations()

    def test_parameters_a_page_runs_with_are_judged_beside_those_of_the_recipe(
        self, fx_ordering: StageOrdering
    ) -> None:
        """Verify a step of a black and white recipe that runs mixed on some page breaks the rule of a mixed page.

        :param fx_ordering: The order of the stages over the built-in processors.
        :type fx_ordering: StageOrdering
        """
        recipe = recipe_of(Stage.CLEANUP, BINARIZE_KEY, {MODE: OutputMode.BW.value})
        laid = {recipe.steps[0].step_id: [{MODE: OutputMode.MIXED.value}]}

        issues = fx_ordering.issues(CLEANUP_BEFORE_LAYOUT, [recipe], laid)

        assert {(issue.kind, issue.other_stage) for issue in issues} == {
            (OrderRuleKind.REQUIRED, Stage.LAYOUT),
            (OrderRuleKind.USUAL, Stage.BACKGROUND),
        }
