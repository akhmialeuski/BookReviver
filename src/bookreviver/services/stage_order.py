"""The order a book puts its image stages in, and what the steps of its recipes say of it.

Layout, Background and Cleanup may stand in any order after Geometry, and each reads the current version of the stage
before it, so the order decides what each of them works on. A processor names in its spec the stages whose results its
step reads (``after_stages``) and those it cannot work without (``requires_after_stages``), the latter possibly only
under some values of its parameters. An order that puts a stage the step usually reads after the stage of the step is
a warning the book may keep. An order that puts a stage the step cannot work without after it is refused when it is
set, with the reason the processor gives.

The rules are read for every step switched on in a recipe of the book, with the defaults of its processor filled in,
so a parameter that a recipe leaves out counts at its default. A run lays the values of the odd or the even pages, of
the group and of the page over the parameters of the recipe, so the rules are read for every set of parameters a step
runs with on a page of the kind of its recipe too (``LaidSteps``). A stage nobody opened yet has no stored recipes, so
its recipes are stored from its defaults first, as opening the stage would, and the order is judged by the steps the
book is to run. A processor the catalogue does not offer has no rules, and one rule broken by the steps of several
recipes is one issue, which names the kinds of page of those recipes.

Setting another order writes the record of the book, which tells the upkeep that every page may read something else
now, and names the cause, so the records of the stages whose input changed go out of date and keep their versions.
"""

import json
from contextlib import suppress
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from attrs import evolve

from bookreviver.domain.errors import InvalidParametersError, NotFoundError
from bookreviver.domain.pages import RecipeKind
from bookreviver.domain.processors import OrderedStages, OrderRuleKind, StageOrderIssue
from bookreviver.domain.stages import Stage, StaleReason
from bookreviver.services.step_params import PageLayers

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence

    from bookreviver.core.book import Book
    from bookreviver.core.plugins import ProcessorCatalog
    from bookreviver.domain.books import BookRecord
    from bookreviver.domain.ids import PageId, StepId
    from bookreviver.domain.metadata import MetadataMap
    from bookreviver.domain.pages import Page
    from bookreviver.domain.recipes import Recipe, Step
    from bookreviver.domain.stages import StageOrder
    from bookreviver.ports.persistence import BookRepositories
    from bookreviver.services.recipes import RecipeBook


class StageOrdering:
    """Reads and sets the order of the image stages of a book, built once by the container."""

    def __init__(self, *, processors: ProcessorCatalog, recipes: RecipeBook) -> None:
        """Read the rules of the stages from the processors of the application.

        :param processors: The processors the application can run.
        :type processors: ProcessorCatalog
        :param recipes: The recipes of the books, which store the recipes a stage starts with.
        :type recipes: RecipeBook
        """
        self._processors = processors
        self._recipes = recipes

    async def read(self, book: Book) -> OrderedStages:
        """Read the order of the stages of a book with the steps of its recipes that it puts off their place.

        :param book: The book.
        :type book: Book
        :returns: The order and its issues.
        :rtype: OrderedStages
        :raises NotFoundError: If the book is not stored.
        """
        await self._start_recipes(book)

        def work(repos: BookRepositories) -> OrderedStages:
            """Read the order and the recipes from one snapshot.

            :param repos: Repositories of the transaction.
            :type repos: BookRepositories
            :returns: The order and its issues.
            :rtype: OrderedStages
            """
            order = repos.book_record.get().stage_order
            recipes = repos.recipes.list_all()

            return OrderedStages(order=order, issues=self.issues(order, recipes, LaidSteps(repos).of(recipes)))

        return await book.read(work)

    async def change(self, book: Book, order: StageOrder) -> OrderedStages:
        """Give a book another order of its image stages, unless a step of its recipes cannot work in it.

        :param book: The book.
        :type book: Book
        :param order: The new order.
        :type order: StageOrder
        :returns: The order the book keeps now, with its issues.
        :rtype: OrderedStages
        :raises NotFoundError: If the book is not stored.
        :raises InvalidParametersError: If a step switched on in a recipe of the book reads a stage the order puts
                                        after the stage of the step and cannot work without it. The message gives the
                                        reason of each.
        """
        await self._start_recipes(book)

        def work(repos: BookRepositories, book_record: BookRecord) -> OrderedStages:
            """Check the order against the recipes and write it, naming the cause, when it is another one.

            :param repos: Repositories of the transaction.
            :type repos: BookRepositories
            :param book_record: Record of the book at the start of the change.
            :type book_record: BookRecord
            :returns: The order and its issues.
            :rtype: OrderedStages
            :raises InvalidParametersError: If a step cannot work in the order.
            """
            recipes = repos.recipes.list_all()
            issues = self.issues(order, recipes, LaidSteps(repos).of(recipes))
            if refused := [issue.text for issue in issues if issue.kind is OrderRuleKind.REQUIRED]:
                raise InvalidParametersError(' '.join(refused))

            if order != book_record.stage_order:
                repos.page_stages.name_cause(StaleReason.STAGES)
                repos.book_record.update(evolve(book_record, stage_order=order, updated_at=datetime.now(UTC)))
            return OrderedStages(order=order, issues=issues)

        return await book.change(work)

    async def _start_recipes(self, book: Book) -> None:
        """Store the recipes each image stage starts with where the stage has none yet.

        A stage none of whose processors is installed has no recipe to start with, and no step to judge.

        :param book: The book.
        :type book: Book
        :raises NotFoundError: If the book is not stored.
        """
        for stage in Stage.movable():
            with suppress(NotFoundError):
                await self._recipes.recipes(book, stage)

    def issues(
        self,
        order: StageOrder,
        recipes: Sequence[Recipe],
        laid: Mapping[StepId, Sequence[MetadataMap]] | None = None,
    ) -> tuple[StageOrderIssue, ...]:
        """Find the steps of the recipes that read a stage the order puts after their own.

        :param order: An order of the stages.
        :type order: StageOrder
        :param recipes: The recipes of the book.
        :type recipes: Sequence[Recipe]
        :param laid: The other parameters each step runs with on the pages of the book, as ``LaidSteps`` gives them,
                     or None for the recipes alone.
        :type laid: Mapping[StepId, Sequence[MetadataMap]] | None
        :returns: One issue for each broken rule, however many steps break it, in the order of the stages and of the
                  steps, with the kinds of page of every recipe whose step breaks it.
        :rtype: tuple[StageOrderIssue, ...]
        """
        found: dict[tuple[str, OrderRuleKind, str, str], StageOrderIssue] = {}
        for recipe in sorted(recipes, key=lambda recipe: order.position(recipe.stage)):
            for step in recipe.steps:
                for issue in self._broken(order, step, (step.params, *(laid or {}).get(step.step_id, ()))):
                    key = (issue.processor_key, issue.kind, issue.other_stage, issue.reason)
                    known = found.get(key, issue)
                    found[key] = evolve(known, kinds=_with(known.kinds, recipe.kind))

        return tuple(found.values())

    def _broken(self, order: StageOrder, step: Step, param_sets: Sequence[MetadataMap]) -> Iterator[StageOrderIssue]:
        """Give the rules of a step that the order breaks under any of the parameters it runs with.

        :param order: An order of the stages.
        :type order: StageOrder
        :param step: A step of a recipe.
        :type step: Step
        :param param_sets: The parameters of the recipe and those laid for the pages, each judged on its own.
        :type param_sets: Sequence[MetadataMap]
        :returns: The issues, none for a step switched off or whose processor is not installed, and none of a set of
                  parameters its processor no longer accepts, which a run of the step reports.
        :rtype: Iterator[StageOrderIssue]
        """
        if not step.enabled:
            return

        try:
            processor = self._processors.get(step.processor_key)
        except NotFoundError:
            return

        spec = processor.spec
        rules = (
            *((OrderRuleKind.USUAL, rule) for rule in spec.after_stages),
            *((OrderRuleKind.REQUIRED, rule) for rule in spec.requires_after_stages),
        )
        broken = [(kind, rule) for kind, rule in rules if order.position(rule.stage) > order.position(spec.stage)]

        for params in param_sets:
            try:
                checked = processor.validate_params(params)
            except InvalidParametersError:
                continue

            for kind, rule in broken:
                if rule.holds(checked):
                    yield StageOrderIssue(
                        stage=spec.stage,
                        processor_key=spec.key,
                        kind=kind,
                        other_stage=rule.stage,
                        reason=rule.reason,
                    )


def _with(kinds: tuple[RecipeKind, ...], kind: RecipeKind) -> tuple[RecipeKind, ...]:
    """Add a kind of page to those of an issue, in the order the kinds are declared.

    :param kinds: The kinds the issue names.
    :type kinds: tuple[RecipeKind, ...]
    :param kind: The kind of the recipe of another step that breaks the rule.
    :type kind: RecipeKind
    :returns: The kinds with the new one, each once.
    :rtype: tuple[RecipeKind, ...]
    """
    return tuple(each for each in RecipeKind if each in {*kinds, kind})


class LaidSteps:
    """The parameters the steps of the recipes run with on the pages of a book, besides those of the recipes.

    A run lays the values of the odd or the even pages, of the group and of the page over the parameters of the recipe
    (``PageLayers``), so a page may run a step with parameters no recipe has. Only the pages of the kind of a recipe
    run its steps, and a leaf the program drew runs none.

    :ivar repos: Repositories of the transaction, which are only read.
    """

    def __init__(self, repos: BookRepositories) -> None:
        """Read the values of the parts of the book once, for every step.

        :param repos: Repositories of the transaction, which are only read.
        :type repos: BookRepositories
        """
        self.repos = repos

        self._parts = list(repos.step_values.list_all())
        self._pages: list[Page] | None = None
        self._positions: dict[PageId, int] | None = None

    def of(self, recipes: Sequence[Recipe]) -> dict[StepId, list[MetadataMap]]:
        """Give the sets of parameters each step runs with on a page that changes some of them.

        :param recipes: The recipes of the book.
        :type recipes: Sequence[Recipe]
        :returns: For each step that a part of the book or a page changes, every distinct set it runs with on a page.
        :rtype: dict[StepId, list[MetadataMap]]
        """
        laid: dict[StepId, list[MetadataMap]] = {}
        for recipe in recipes:
            for step in recipe.steps:
                if found := self._of_step(recipe, step):
                    laid[step.step_id] = found

        return laid

    def _of_step(self, recipe: Recipe, step: Step) -> list[MetadataMap]:
        """Give the sets of parameters one step runs with on the pages of the kind of its recipe.

        :param recipe: The recipe of the step.
        :type recipe: Recipe
        :param step: The step.
        :type step: Step
        :returns: Every distinct set, none for a step no part of the book and no page changes.
        :rtype: list[MetadataMap]
        """
        if not step.enabled:
            return []

        pages = [page for page in self._all_pages() if page.recipe_kind is recipe.kind]
        if not pages:
            return []

        parts = any(values.step_id == step.step_id for values in self._parts)
        states = self.repos.page_step_states.list_for_step([page.id for page in pages], recipe.stage, step.step_id)
        own = {state.page_id: state.params for state in states if state.params}
        if not (parts or own):
            return []

        found: dict[str, MetadataMap] = {}
        for page in pages:
            if not parts and page.id not in own:
                continue

            layers = PageLayers(page, parts=self._parts, position=self._position(page) if parts else None)
            params = layers.lay(self.repos, step.step_id, step.params, own.get(page.id))
            found[json.dumps(params, sort_keys=True, default=str)] = params

        return list(found.values())

    def _all_pages(self) -> list[Page]:
        """Read the pages of the book that run steps, once.

        :returns: The pages, without the leaves the program drew.
        :rtype: list[Page]
        """
        if self._pages is None:
            self._pages = [page for page in self.repos.pages.list_all() if not page.is_leaf]
        return self._pages

    def _position(self, page: Page) -> int | None:
        """Give the place of a page in the book from 1, reading the order of the book once.

        :param page: The page.
        :type page: Page
        :returns: The place, or None for a page the order does not hold, which then counts it itself.
        :rtype: int | None
        """
        if self._positions is None:
            order = self.repos.pages.order().page_ids
            self._positions = {page_id: place + 1 for place, page_id in enumerate(order)}
        return self._positions.get(page.id)
