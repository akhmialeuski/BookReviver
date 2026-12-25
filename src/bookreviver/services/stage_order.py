"""The order a book puts its image stages in, and what the steps of its recipes say of it.

Layout, Background and Cleanup may stand in any order after Geometry, and each reads the current version of the stage
before it, so the order decides what each of them works on. A processor names in its spec the stages whose results its
step reads (``after_stages``) and those it cannot work without (``requires_after_stages``), the latter possibly only
under some values of its parameters. An order that puts a stage the step usually reads after the stage of the step is
a warning the book may keep. An order that puts a stage the step cannot work without after it is refused when it is
set, with the reason the processor gives.

The rules are read for every step switched on in a recipe of the book, with the defaults of its processor filled in,
so a parameter that a recipe leaves out counts at its default. A stage nobody opened yet has no stored recipes, so its
recipes are stored from its defaults first, as opening the stage would, and the order is judged by the steps the book
is to run. A processor the catalogue does not offer has no rules,
and one rule broken by the steps of several recipes is one issue.

Setting another order writes the record of the book, which tells the upkeep that every page may read something else
now, and names the cause, so the records of the stages whose input changed go out of date and keep their versions.
"""

from contextlib import suppress
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from attrs import evolve

from bookreviver.domain.errors import InvalidParametersError, NotFoundError
from bookreviver.domain.processors import OrderedStages, OrderRuleKind, StageOrderIssue
from bookreviver.domain.stages import Stage, StaleReason

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from bookreviver.core.book import Book
    from bookreviver.core.plugins import ProcessorCatalog
    from bookreviver.domain.books import BookRecord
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
            return OrderedStages(order=order, issues=self.issues(order, repos.recipes.list_all()))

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
            issues = self.issues(order, repos.recipes.list_all())
            if refused := [issue.reason for issue in issues if issue.kind is OrderRuleKind.REQUIRED]:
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

    def issues(self, order: StageOrder, recipes: Sequence[Recipe]) -> tuple[StageOrderIssue, ...]:
        """Find the steps of the recipes that read a stage the order puts after their own.

        :param order: An order of the stages.
        :type order: StageOrder
        :param recipes: The recipes of the book.
        :type recipes: Sequence[Recipe]
        :returns: One issue for each broken rule, however many steps break it, in the order of the stages and of the
                  steps.
        :rtype: tuple[StageOrderIssue, ...]
        """
        found: dict[tuple[str, OrderRuleKind, str], StageOrderIssue] = {}
        for recipe in sorted(recipes, key=lambda recipe: order.position(recipe.stage)):
            for step in recipe.steps:
                for issue in self._broken(order, step):
                    found.setdefault((issue.processor_key, issue.kind, issue.other_stage), issue)
        return tuple(found.values())

    def _broken(self, order: StageOrder, step: Step) -> Iterator[StageOrderIssue]:
        """Give the rules of a step that the order breaks.

        :param order: An order of the stages.
        :type order: StageOrder
        :param step: A step of a recipe.
        :type step: Step
        :returns: The issues, none for a step switched off, whose processor is not installed, or whose stored
                  parameters its processor no longer accepts, which a run of the step reports.
        :rtype: Iterator[StageOrderIssue]
        """
        if not step.enabled:
            return

        try:
            processor = self._processors.get(step.processor_key)
        except NotFoundError:
            return

        try:
            params = processor.validate_params(step.params)
        except InvalidParametersError:
            return

        spec = processor.spec

        for kind, rules in (
            (OrderRuleKind.USUAL, spec.after_stages),
            (OrderRuleKind.REQUIRED, spec.requires_after_stages),
        ):
            for rule in rules:
                if rule.holds(params) and order.position(rule.stage) > order.position(spec.stage):
                    yield StageOrderIssue(
                        stage=spec.stage,
                        processor_key=spec.key,
                        kind=kind,
                        other_stage=rule.stage,
                        reason=rule.reason,
                    )
