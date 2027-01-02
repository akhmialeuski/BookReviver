"""Tests for the order of steps the built-in processors ask for in their specs.

The specs are read through the entry points as the application reads them, so a rule that names a processor under a
wrong key is found here.
"""

from graphlib import TopologicalSorter
from typing import TYPE_CHECKING

from delayed_assert import assert_expectations, expect

from bookreviver.app.recipe_defaults import load_default_recipes
from bookreviver.app.settings import ProcessingSettings
from bookreviver.domain.pages import RecipeKind
from bookreviver.domain.processors import OrderRuleKind
from bookreviver.domain.recipes import Step
from bookreviver.domain.stages import Stage
from bookreviver.services.recipe_order import RecipeOrder

if TYPE_CHECKING:
    from bookreviver.app.plugins import EntryPointCatalog
    from bookreviver.domain.processors import ProcessorSpec

MARGINS_KEY: str = 'geometry.normalize'
CROP_KEY: str = 'geometry.crop'
DESPECKLE_KEY: str = 'cleanup.despeckle'
BINARIZE_KEY: str = 'cleanup.binarize'
THICKNESS_KEY: str = 'cleanup.thickness'
TEXT_SIZE_KEY: str = 'geometry.text_size'
CORRECTIONS_KEY: str = 'proofreading.lines'
LOCAL_PROOF_KEY: str = 'proofreading.local'


def spec_of(processors: EntryPointCatalog, key: str) -> ProcessorSpec:
    """Find the spec of a processor.

    :param processors: The catalogue of the processors.
    :type processors: EntryPointCatalog
    :param key: Key of the processor.
    :type key: str
    :returns: Its spec.
    :rtype: ProcessorSpec
    """
    return processors.get(key).spec


class TestOrderRules:
    """Tests for the rules in the specs of the built-in processors."""

    def test_every_rule_names_another_processor_of_the_same_stage(self, fx_processors: EntryPointCatalog) -> None:
        """Verify a rule never names a processor that is not offered, itself, or one of another stage.

        :param fx_processors: The catalogue of the built-in processors.
        :type fx_processors: EntryPointCatalog
        """
        stages = {spec.key: spec.stage for spec in fx_processors.specs()}
        wrong = [
            f'{spec.key} names {rule.processor_key}'
            for spec in fx_processors.specs()
            for rule in (*spec.after, *spec.before, *spec.requires_after)
            if rule.processor_key == spec.key or stages.get(rule.processor_key) is not spec.stage
        ]
        assert wrong == []

    def test_every_rule_has_a_reason_the_reader_can_use(self, fx_processors: EntryPointCatalog) -> None:
        """Verify the reason of every rule and of every kept step is a sentence, which the interface shows as it is.

        :param fx_processors: The catalogue of the built-in processors.
        :type fx_processors: EntryPointCatalog
        """
        specs = fx_processors.specs()
        reasons = [
            *(rule.reason for spec in specs for rule in (*spec.after, *spec.before, *spec.requires_after)),
            *(spec.required_in_recipe for spec in specs if spec.required_in_recipe),
        ]
        assert reasons
        assert all(reason.endswith('.') and ' ' in reason and '_' not in reason for reason in reasons)

    def test_the_rules_can_all_be_met_at_once(self, fx_processors: EntryPointCatalog) -> None:
        """Verify no processor has to come before another that has to come before it, which no order could satisfy.

        :param fx_processors: The catalogue of the built-in processors.
        :type fx_processors: EntryPointCatalog
        """
        later: dict[str, set[str]] = {spec.key: set() for spec in fx_processors.specs()}
        for spec in fx_processors.specs():
            for rule in (*spec.after, *spec.requires_after):
                later[spec.key].add(rule.processor_key)
            for rule in spec.before:
                later[rule.processor_key].add(spec.key)
        # A cycle raises graphlib.CycleError
        assert set(TopologicalSorter(later).static_order()) == set(later)

    def test_every_recipe_a_stage_starts_with_is_in_its_usual_order(self, fx_processors: EntryPointCatalog) -> None:
        """Verify the templates a new book gets carry no mark of a step out of its place, and miss no kept step.

        :param fx_processors: The catalogue of the built-in processors.
        :type fx_processors: EntryPointCatalog
        """
        order = RecipeOrder(fx_processors)
        defaults = load_default_recipes(ProcessingSettings().recipes_file)
        marked = [
            f'{stage}: {kind}'
            for stage in Stage
            for kind, template in defaults.for_stage(stage).items()
            for steps in (
                [Step(processor_key=key, enabled=key not in template.off) for key in template.processor_keys],
            )
            if order.issues(steps) or order.missing(stage, steps)
        ]
        assert marked == []

    def test_margins_is_the_one_step_every_recipe_keeps(self, fx_processors: EntryPointCatalog) -> None:
        """Verify the page size of the book comes from one step every Geometry recipe keeps, and no other is kept.

        :param fx_processors: The catalogue of the built-in processors.
        :type fx_processors: EntryPointCatalog
        """
        kept = {spec.key: spec.stage for spec in fx_processors.specs() if spec.required_in_recipe}
        assert kept == {MARGINS_KEY: Stage.GEOMETRY}

    def test_margins_must_follow_select_content_and_despeckle_and_thickness_must_follow_binarization(
        self, fx_processors: EntryPointCatalog
    ) -> None:
        """Verify the steps that lose their meaning without the one before them require their place.

        :param fx_processors: The catalogue of the built-in processors.
        :type fx_processors: EntryPointCatalog
        """
        required = {
            key: [rule.processor_key for rule in spec_of(fx_processors, key).requires_after]
            for key in (MARGINS_KEY, DESPECKLE_KEY, THICKNESS_KEY)
        }
        assert required == {MARGINS_KEY: [CROP_KEY], DESPECKLE_KEY: [BINARIZE_KEY], THICKNESS_KEY: [BINARIZE_KEY]}

    def test_the_corrections_must_follow_the_model_that_suggests(self, fx_processors: EntryPointCatalog) -> None:
        """Verify a model step put after the corrections is a required place broken, since the reader never sees it.

        :param fx_processors: The catalogue of the built-in processors.
        :type fx_processors: EntryPointCatalog
        """
        steps = [Step(processor_key=CORRECTIONS_KEY), Step(processor_key=LOCAL_PROOF_KEY)]

        issues = RecipeOrder(fx_processors).issues(steps)

        assert [(issue.kind, issue.other_key) for issue in issues] == [(OrderRuleKind.REQUIRED, LOCAL_PROOF_KEY)]

    def test_every_kind_finishes_geometry_on_the_common_sheet(self) -> None:
        """Guard the last active step of all shipped recipes, including empty pages."""
        templates = load_default_recipes(ProcessingSettings().recipes_file).for_stage(Stage.GEOMETRY)
        assert set(templates) == set(RecipeKind)
        for template in templates.values():
            active = [key for key in template.processor_keys if key not in template.off]
            assert active[-1] == MARGINS_KEY
            assert active.count(MARGINS_KEY) == 1

    def test_every_page_chooses_its_type_right_before_margins(self) -> None:
        """Verify Margins of every kind of page applies the factor that Text size chose last.

        A picture keeps its type, so its Text size only brings it to the resolution of the book.
        """
        templates = load_default_recipes(ProcessingSettings().recipes_file).for_stage(Stage.GEOMETRY)
        measured = {
            kind: template.processor_keys[-2:] == (TEXT_SIZE_KEY, MARGINS_KEY) for kind, template in templates.items()
        }
        kept = {kind for kind, template in templates.items() if template.params.get(TEXT_SIZE_KEY, {}).get('keep_type')}
        expect(measured == dict.fromkeys(RecipeKind, True))
        expect(kept == {RecipeKind.COLOR_PICTURE, RecipeKind.BW_PICTURE})
        assert_expectations()
