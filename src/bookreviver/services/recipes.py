"""The recipes of a book: the ones every stage starts with, and the check of the steps a user puts into one.

A stage that has recipes has exactly one for each kind of page (``RecipeKind``), and a page is processed by the recipe
of its kind. The first time a stage is asked for, ``RecipeBook`` creates all of them from ``DefaultRecipes``. A kind
whose template the catalogue cannot build, because a processor it names is not in the catalogue, takes the steps of the
recipe of text pages, and a stage with no template of text pages has no recipe at all.

Every step is checked before it is saved: its processor must exist, belong to the stage of the recipe, and accept its
parameters, which are stored in the form ``validate_params`` returns, defaults filled in, so two recipes that differ in
spelling alone are equal and give the same page versions. The order of the steps is checked too, by ``RecipeOrder``: a
step that stands where its processor cannot work, and a draft without a switched-on step every recipe of the stage
keeps, are refused unless the draft asks for the free order, and a step that stands off its usual place is saved, and
the routes report it through ``RecipeOrder.issues`` and ``RecipeOrder.missing``.

The work of a transaction is synchronous and cannot await, so what a work needs from the book of recipes is synchronous
and takes the ``BookRepositories`` of its transaction: ``get``, ``rewrite`` and ``find_step``, with ``template_draft``,
``check`` and ``installed``, which read no repository. The asynchronous ``recipes``, ``of_kind`` and ``for_pages`` run
on the transactions of the book themselves, ``recipes`` opening a ``Book.change`` of its own to store the defaults, so
they are called outside any work.
"""

from datetime import UTC, datetime, timedelta
from functools import partial
from typing import TYPE_CHECKING
from uuid import uuid4

from attrs import evolve, field, frozen

from bookreviver.domain.errors import InvalidParametersError, NotFoundError
from bookreviver.domain.ids import RecipeId
from bookreviver.domain.pages import RecipeKind
from bookreviver.domain.recipes import OrderMode, Recipe, RecipeDraft, Step
from bookreviver.domain.stages import StaleReason
from bookreviver.services.book_steps import BookSteps

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from bookreviver.core.book import Book
    from bookreviver.core.plugins import BookStep, ProcessorCatalog
    from bookreviver.domain.books import BookRecord
    from bookreviver.domain.ids import PageId, StepId
    from bookreviver.domain.metadata import MetadataMap
    from bookreviver.domain.page_steps import PageStepKey
    from bookreviver.domain.pages import Page
    from bookreviver.domain.recipes import ProfileFileVersion
    from bookreviver.domain.stages import Stage
    from bookreviver.ports.persistence import BookRepositories, RecipeRepository
    from bookreviver.services.recipe_order import RecipeOrder

NO_STEPS: str = 'A recipe needs at least one step.'
ALL_STEPS_OFF: str = 'A recipe needs at least one step that is switched on.'
WRONG_STAGE: str = 'The processor {key} belongs to the {actual} stage, not to the {expected} stage.'
UNKNOWN_PROCESSOR: str = 'There is no processor {key}.'
NO_RECIPE: str = 'The {stage} stage has no recipe, since no processor for it is installed.'


def find_step(recipes: RecipeRepository, key: PageStepKey) -> Step:
    """Find a step by its identifier in the recipes of its stage, where a copy of a step keeps the identifier.

    It is called from the work of a transaction.

    :param recipes: Repository of the transaction to read the recipes from.
    :type recipes: RecipeRepository
    :param key: The page, the stage and the step.
    :type key: PageStepKey
    :returns: The step as the first recipe of the stage that has it holds it.
    :rtype: Step
    :raises NotFoundError: If no recipe of the stage has the step.
    """
    return step_of_stage(recipes, key.stage, key.step_id)


def step_of_stage(recipes: RecipeRepository, stage: Stage, step_id: StepId) -> Step:
    """Find a step by its identifier in the recipes of a stage, from the work of a transaction.

    :param recipes: Repository of the transaction to read the recipes from.
    :type recipes: RecipeRepository
    :param stage: The stage whose recipes hold the step.
    :type stage: Stage
    :param step_id: The step.
    :type step_id: StepId
    :returns: The step as the first recipe of the stage that has it holds it.
    :rtype: Step
    :raises NotFoundError: If no recipe of the stage has the step.
    """
    for recipe in recipes.list_for_stage(stage):
        for step in recipe.steps:
            if step.step_id == step_id:
                return step
    raise NotFoundError(step_id)


@frozen(kw_only=True)
class RecipeTemplate:
    """The steps of a recipe a stage starts with for one kind of page.

    :ivar processor_keys: Keys of the processors of the steps, which run with their default parameters unless the
                          template gives others.
    :ivar params: Parameters of some of the steps, by the key of the processor, which the defaults fill out.
    :ivar off: Keys of the processors whose steps are in the recipe but switched off.
    """

    processor_keys: tuple[str, ...]
    params: Mapping[str, MetadataMap] = field(factory=dict)
    off: frozenset[str] = frozenset()


class DefaultRecipes:
    """The templates of the recipes each stage starts with, one for each kind of page."""

    def __init__(self, templates: Mapping[Stage, Mapping[RecipeKind, RecipeTemplate]]) -> None:
        """Start from the given templates.

        :param templates: Templates by stage and kind.
        :type templates: Mapping[Stage, Mapping[RecipeKind, RecipeTemplate]]
        """
        self._templates = templates

    def for_stage(self, stage: Stage) -> Mapping[RecipeKind, RecipeTemplate]:
        """Return the templates of a stage by the kind of page they are for.

        :param stage: The stage.
        :type stage: Stage
        :returns: The templates, none for a stage that has no recipe by default.
        :rtype: Mapping[RecipeKind, RecipeTemplate]
        """
        return self._templates.get(stage, dict[RecipeKind, RecipeTemplate]())


class RecipeBook:
    """Finds the recipes of a book, creates the default ones, and checks the steps of a recipe."""

    def __init__(self, *, processors: ProcessorCatalog, defaults: DefaultRecipes, order: RecipeOrder) -> None:
        """Work over the ports of one request or job.

        :param processors: The processors the application can run.
        :type processors: ProcessorCatalog
        :param defaults: The recipes a stage starts with.
        :type defaults: DefaultRecipes
        :param order: The check of the order of the steps.
        :type order: RecipeOrder
        """
        self._processors = processors
        self._defaults = defaults
        self._order = order
        self._book_steps = BookSteps(processors)

    async def recipes(
        self, book: Book, stage: Stage, *, checking: Callable[[BookRepositories], object] | None = None
    ) -> list[Recipe]:
        """Return the recipes of a stage, one for each kind of page, creating them when the stage is first asked for.

        Called outside any work, since it runs the transactions itself. It reads in a transaction that only reads,
        and opens a ``Book.change`` of its own only when the stage has no recipes yet, where it reads again, since a
        task that ran at the same time may have stored them first, and adds the defaults only if they are still missing.

        A caller that has to read something else before it goes on, such as the pages of a run, hands the read in as
        ``checking``, which runs first in the transaction that reads the recipes. When the recipes are stored that
        transaction is the only one, where a read of the caller beside this call would be a second snapshot of the
        database.

        :param book: The open book owning the recipes.
        :type book: Book
        :param stage: The stage.
        :type stage: Stage
        :param checking: Function over the repositories of the reading transaction, run before the recipes are read,
                         whose exceptions go to the caller, or None for no check.
        :type checking: Callable[[BookRepositories], object] | None
        :returns: The recipes in the order of the kinds.
        :rtype: list[Recipe]
        :raises NotFoundError: If the book does not exist, the stage has no recipe by default, or none of its
                               processors is installed.
        """

        def read(repos: BookRepositories) -> list[Recipe]:
            """Run the check of the caller, then read the stored recipes of the stage.

            :param repos: Repositories of the transaction that only reads.
            :type repos: BookRepositories
            :returns: The stored recipes, none before the stage has been used.
            :rtype: list[Recipe]
            """
            if checking is not None:
                checking(repos)
            return self._stored(repos, stage)

        def store(repos: BookRepositories, _book_record: BookRecord) -> list[Recipe]:
            """Read the recipes again and, when the stage still has none, store the defaults.

            :param repos: Repositories of the transaction that changes the book.
            :type repos: BookRepositories
            :param _book_record: The record of the book as the change finds it, which the work does not need.
            :type _book_record: BookRecord
            :returns: The recipes in the order of the kinds.
            :rtype: list[Recipe]
            :raises NotFoundError: If the stage has no recipe by default, or none of its processors is installed.
            """
            if found := self._stored(repos, stage):
                return found
            moment = datetime.now(UTC)
            steps = self._starting_steps(stage)
            built = [
                Recipe(
                    id=RecipeId(uuid4()),
                    stage=stage,
                    kind=kind,
                    steps=steps[kind],
                    # A microsecond apart, so the recipes are listed in the order of the kinds
                    created_at=moment + timedelta(microseconds=index),
                    updated_at=moment,
                )
                for index, kind in enumerate(RecipeKind)
            ]
            repos.recipes.add_many(built)
            return built

        if found := await book.read(read):
            return found
        return await book.change(store)

    def _stored(self, repos: BookRepositories, stage: Stage) -> list[Recipe]:
        """Read the stored recipes of a stage, each with the parameters of its steps as their processors write them now.

        :param repos: Repositories of the transaction the caller runs in.
        :type repos: BookRepositories
        :param stage: The stage.
        :type stage: Stage
        :returns: The recipes in the order they were created, which are none before the stage has been used.
        :rtype: list[Recipe]
        """
        return [self._current(recipe) for recipe in repos.recipes.list_for_stage(stage)]

    def _current(self, recipe: Recipe) -> Recipe:
        """Give a stored recipe with the parameters of every step as their processors write them now.

        A processor that gains a parameter after a recipe was saved leaves the stored step without it, while a form
        opened on the step fills it in and so changes the draft, which no one made. The stored recipe is left as it is,
        and a step whose processor is gone or refuses its stored parameters is given as stored, which a run reports.

        :param recipe: The recipe as stored.
        :type recipe: Recipe
        :returns: The recipe with the checked parameters of each step it could check.
        :rtype: Recipe
        """
        return recipe.checked(partial(self._check_step, recipe.stage))

    async def of_kind(self, book: Book, stage: Stage, kind: RecipeKind) -> Recipe:
        """Return the recipe of a stage for one kind of page, called outside any work as ``recipes`` is.

        :param book: The open book owning the recipe.
        :type book: Book
        :param stage: The stage.
        :type stage: Stage
        :param kind: The kind of page.
        :type kind: RecipeKind
        :returns: The recipe.
        :rtype: Recipe
        :raises NotFoundError: If the stage has no recipe by default, or none of its processors is installed.
        """
        return next(recipe for recipe in await self.recipes(book, stage) if recipe.kind is kind)

    async def for_pages(self, book: Book, stage: Stage, pages: Sequence[Page]) -> dict[PageId, Recipe]:
        """Choose the recipe of each page of a stage, which is the recipe of the kind of the page.

        Called outside any work, as ``recipes`` is.

        :param book: The open book owning the pages.
        :type book: Book
        :param stage: The stage.
        :type stage: Stage
        :param pages: The pages.
        :type pages: Sequence[Page]
        :returns: The recipe of each page, by page identifier.
        :rtype: dict[PageId, Recipe]
        :raises NotFoundError: If the stage has no recipe by default, or none of its processors is installed.
        """
        by_kind = {recipe.kind: recipe for recipe in await self.recipes(book, stage)}
        return {page.id: by_kind[page.recipe_kind] for page in pages}

    def template_draft(self, stage: Stage, kind: RecipeKind) -> RecipeDraft:
        """Return the draft of the steps the recipe of a kind starts with, which a reset puts back into the recipe.

        The steps are those of the built-in template of the kind, or of the recipe of text pages when the template
        cannot be built here.

        :param stage: The stage.
        :type stage: Stage
        :param kind: The kind of page the recipe is for.
        :type kind: RecipeKind
        :returns: The draft, whose steps are checked and each have a new identifier, in the free order.
        :rtype: RecipeDraft
        :raises NotFoundError: If the stage has no recipe by default, or none of its processors is installed.
        """
        return RecipeDraft(steps=self._starting_steps(stage)[kind], order=OrderMode.FREE)

    def get(self, repos: BookRepositories, recipe_id: RecipeId, *, stage: Stage | None = None) -> Recipe:
        """Return a recipe of the book, of the given stage when one is named.

        :param repos: Repositories of the transaction the caller runs in.
        :type repos: BookRepositories
        :param recipe_id: Identifier of the recipe.
        :type recipe_id: RecipeId
        :param stage: Stage the recipe must process, or None for any.
        :type stage: Stage | None
        :returns: The recipe.
        :rtype: Recipe
        :raises NotFoundError: If the recipe does not exist or processes another stage.
        """
        recipe = repos.recipes.get(recipe_id)
        if stage is not None and recipe.stage is not stage:
            raise NotFoundError(recipe_id)
        return recipe

    def rewrite(self, repos: BookRepositories, recipe: Recipe, draft: RecipeDraft) -> Recipe:
        """Store new steps of a recipe, in the transaction of the caller, which this never opens.

        :param repos: Repositories of the transaction the caller runs in.
        :type repos: BookRepositories
        :param recipe: The recipe to change.
        :type recipe: Recipe
        :param draft: New steps, which are checked against their processors and their order.
        :type draft: RecipeDraft
        :returns: The recipe as stored, which the transaction of the caller commits.
        :rtype: Recipe
        :raises InvalidParametersError: If a step does not fit its processor, or in the usual order stands off a
                                        required place or leaves out a step every recipe of the stage keeps.
        """
        changed = evolve(
            recipe,
            steps=self.check(recipe.stage, draft.steps, order=draft.order),
            updated_at=datetime.now(UTC),
        )
        repos.page_stages.stale_reason = StaleReason.RECIPE
        repos.recipes.update(changed)
        return changed

    def check(self, stage: Stage, steps: Sequence[Step], *, order: OrderMode = OrderMode.USUAL) -> tuple[Step, ...]:
        """Check the steps of a recipe of a stage and return them with their parameters in checked form.

        :param stage: Stage the recipe processes.
        :type stage: Stage
        :param steps: The steps as a user gave them.
        :type steps: Sequence[Step]
        :param order: Whether a step that stands where it cannot work, and a step every recipe of the stage keeps that
                      the steps go without, are refused or only warned of. Steps that were stored before, or that are
                      only previewed, are checked in the free order.
        :type order: OrderMode
        :returns: The steps with the defaults of each processor filled in.
        :rtype: tuple[Step, ...]
        :raises InvalidParametersError: If there is no step or every step is switched off, a processor does not exist
                                        or belongs to another stage, a parameter is wrong, or in the usual order a
                                        step stands off a required place or a step every recipe of the stage keeps is
                                        missing.
        """
        if not steps:
            raise InvalidParametersError(NO_STEPS)
        if not any(step.enabled for step in steps):
            raise InvalidParametersError(ALL_STEPS_OFF)
        checked = tuple(self._check_step(stage, step) for step in steps)
        self._order.enforce(stage, checked, order)
        return checked

    def _check_step(self, stage: Stage, step: Step) -> Step:
        """Check one step.

        :param stage: Stage the recipe processes.
        :type stage: Stage
        :param step: The step as a user gave it.
        :type step: Step
        :returns: The step with its checked parameters.
        :rtype: Step
        :raises InvalidParametersError: If the processor does not exist or belongs to another stage, or a parameter is
                                        wrong.
        """
        try:
            processor = self._processors.get(step.processor_key)
        except NotFoundError as error:
            raise InvalidParametersError(UNKNOWN_PROCESSOR.format(key=step.processor_key)) from error
        if processor.spec.stage is not stage:
            err_msg = WRONG_STAGE.format(
                key=step.processor_key, actual=processor.spec.stage.label, expected=stage.label
            )
            raise InvalidParametersError(err_msg)
        return evolve(step, params=processor.validate_params(step.params))

    def retyped(self, recipe: Recipe, step: Step, order: OrderMode) -> Step:
        """Check a step of a recipe that is given another type, at the place the step has in the recipe.

        The processor of the new type must exist and belong to the stage of the recipe, and the order of the recipe
        must let it stand where the step stands, as it would for a step added there.

        :param recipe: A recipe that holds the step.
        :type recipe: Recipe
        :param step: The step with its new type and the parameters it starts the type with, which the defaults of the
                     processor fill out.
        :type step: Step
        :param order: Whether a type that would stand where it cannot work, or take the place of the step every recipe
                      of the stage keeps, is refused or only warned of.
        :type order: OrderMode
        :returns: The step with its checked parameters.
        :rtype: Step
        :raises InvalidParametersError: If the processor does not exist or belongs to another stage, a parameter is
                                        wrong, or in the usual order the step would stand off a required place or the
                                        recipe would lose a step every recipe of the stage keeps.
        """
        checked = self._check_step(recipe.stage, step)
        after = tuple(checked if held.step_id == step.step_id else held for held in recipe.steps)
        self._order.enforce_change(recipe.stage, recipe.steps, after, order)
        return checked

    def unattended(self, step: Step) -> bool:
        """Tell whether a step decides by itself what to do with a page, so its stage may run without the user asking.

        :param step: A step of a recipe.
        :type step: Step
        :returns: Whether the processor of the step is installed and says so in its spec.
        :rtype: bool
        """
        return self._offers(step.processor_key) and self._processors.get(step.processor_key).spec.unattended

    def steps_of_file(self, steps: Sequence[Step], version: ProfileFileVersion) -> list[Step]:
        """Read the steps of a profile file as the current format states them, through every installed processor.

        :param steps: The steps of the file, in their order.
        :type steps: Sequence[Step]
        :param version: Version of the format the file was written in.
        :type version: ProfileFileVersion
        :returns: The steps with the parameters each processor moved where the current format keeps them.
        :rtype: list[Step]
        """
        for spec in self._processors.specs():
            steps = self._processors.get(spec.key).steps_of_file(steps, version)

        return list(steps)

    def order_of_file(self, stage: Stage, steps: Sequence[Step], order: OrderMode) -> OrderMode:
        """Choose the order a profile file is stored in, refusing a step of the usual order off a required place.

        A file that goes without a step every recipe of the stage keeps is stored in the free order, which is how a
        stored recipe without one is opened. Its other steps are still held to the order the file asks for.

        :param stage: Stage the recipe processes.
        :type stage: Stage
        :param steps: The steps of the file, in their order.
        :type steps: Sequence[Step]
        :param order: The order the file asks for.
        :type order: OrderMode
        :returns: The order the file asks for, or the free order if the steps go without a kept step.
        :rtype: OrderMode
        :raises InvalidParametersError: If the file asks for the usual order and a step stands off a required place.
        """
        if not self._order.missing(stage, steps):
            return order

        # An empty recipe goes without every kept step, so only a step off a required place is refused here
        self._order.enforce_change(stage, (), steps, order)
        return OrderMode.FREE

    def installed(self, steps: Sequence[Step]) -> tuple[tuple[Step, ...], tuple[str, ...]]:
        """Split steps into those whose processor the catalogue offers and the keys of the processors it does not.

        :param steps: Steps of a saved recipe, whose processors may have been removed from the application since.
        :type steps: Sequence[Step]
        :returns: The steps that can run, in their order, and the distinct keys of the processors that are missing.
        :rtype: tuple[tuple[Step, ...], tuple[str, ...]]
        """
        kept = tuple(step for step in steps if self._offers(step.processor_key))
        missing = dict.fromkeys(step.processor_key for step in steps if not self._offers(step.processor_key))
        return kept, tuple(missing)

    def leaves_to_book(self, recipe: Recipe, *, through_step_id: StepId | None = None) -> bool:
        """Tell whether a run of the recipe has a step that takes a field of its parameters from the book.

        :param recipe: Recipe of the stage.
        :type recipe: Recipe
        :param through_step_id: The last step the run goes over, or None for every step that is on.
        :type through_step_id: StepId | None
        :returns: Whether a step the run goes over leaves a field to the book.
        :rtype: bool
        """
        return self._book_steps.leaves_to_book(recipe, through_step_id=through_step_id)

    def book_stages(self) -> list[Stage]:
        """List the stages an installed plugin that reads the book belongs to, in the order of the pipeline.

        :returns: The stages whose recipes may hold a step that reads the book.
        :rtype: list[Stage]
        """
        return self._book_steps.stages()

    def book_steps_of(self, recipe: Recipe) -> list[tuple[int, BookStep]]:
        """Find the steps of a recipe whose plugin reads the book, which are the steps a measure writes into.

        :param recipe: A recipe of the book.
        :type recipe: Recipe
        :returns: The place of each step among the steps of the recipe and the half of its plugin that reads the book,
                  the first of each processor, in their order, none when no step of the recipe reads the book.
        :rtype: list[tuple[int, BookStep]]
        """
        return [(place, book_step) for place, _, book_step in self._book_steps.first_of_each(enumerate(recipe.steps))]

    def _buildable(self, stage: Stage) -> dict[RecipeKind, RecipeTemplate]:
        """List the built-in templates of a stage whose processors are all installed.

        :param stage: The stage.
        :type stage: Stage
        :returns: The templates the application can build, by the kind of page.
        :rtype: dict[RecipeKind, RecipeTemplate]
        """
        return {
            kind: template
            for kind, template in self._defaults.for_stage(stage).items()
            if all(self._offers(key) for key in template.processor_keys)
        }

    def _template_steps(self, template: RecipeTemplate) -> tuple[Step, ...]:
        """Build the steps of a built-in template, each with a new identifier.

        :param template: Template whose processors are installed.
        :type template: RecipeTemplate
        :returns: The steps with the parameters of the template and the defaults of each processor.
        :rtype: tuple[Step, ...]
        """
        return tuple(
            Step(
                processor_key=key,
                params=self._processors.get(key).validate_params(template.params.get(key, {})),
                enabled=key not in template.off,
            )
            for key in template.processor_keys
        )

    def _starting_steps(self, stage: Stage) -> dict[RecipeKind, tuple[Step, ...]]:
        """Give the steps the recipe of each kind of a stage starts with, each step with an identifier of its own.

        The recipe of each kind starts with the steps of its built-in template. A kind whose template the catalogue
        cannot build starts with the steps of text pages, which a copy of a step keeps the identifier of.

        :param stage: The stage.
        :type stage: Stage
        :returns: The steps of each kind.
        :rtype: dict[RecipeKind, tuple[Step, ...]]
        :raises NotFoundError: If the stage has no recipe by default, or none of its processors is installed.
        """
        templates = self._buildable(stage)
        if RecipeKind.TEXT not in templates:
            raise NotFoundError(NO_RECIPE.format(stage=stage.label))
        text_steps = self._template_steps(templates[RecipeKind.TEXT])
        steps = {RecipeKind.TEXT: text_steps}
        steps.update(
            (kind, self._template_steps(templates[kind]) if kind in templates else text_steps)
            for kind in RecipeKind
            if kind is not RecipeKind.TEXT
        )
        return steps

    def _offers(self, key: str) -> bool:
        """Tell whether the catalogue has a processor.

        :param key: Key of the processor.
        :type key: str
        :returns: Whether the processor can be run here.
        :rtype: bool
        """
        try:
            self._processors.get(key)
        except NotFoundError:
            return False
        return True
