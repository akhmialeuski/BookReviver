"""Measuring the book: writing what the steps that read the whole book found into the recipes that hold them.

A step whose result on a page depends on the other pages has a half that reads the book (``BookStep``), such as the one
that places every page on one page size. A run of a stage lays what that half works out over the parameters the step
leaves to the book, without writing it anywhere. The ``measure-book`` job of a stage writes it into the parameters of
the step in every recipe of the stage that has one, where the user sees it in the form and may change it. A stage is
measured alone, since each reads only what its own steps made, and one that has not run yet would leave the other with
nothing written. What is measured and how is the plugin's own: ``BookMeasure`` finds the steps, asks each plugin once
for the steps of the stage together, since a plugin may give the recipes of a stage one value they share, and writes
the answers.

The plugins are asked in the order the recipes run their steps, and each is given what the measures of the ones before
it change on each page, as a run would hand it on. Margins is given the factor Text size brings each page to by the
type the measure writes, so one measure writes a type and a sheet that belong together, even when the targets of the
type changed since the pages were run.

Changing the parameters of a recipe leaves the pages it processed stale by the rules every change of a recipe follows,
and runs nothing.
"""

from typing import TYPE_CHECKING

from attrs import evolve, frozen

from bookreviver.core.content import BookContent
from bookreviver.domain.errors import ConflictError
from bookreviver.domain.recipes import OrderMode, RecipeDraft
from bookreviver.services.book_steps import BookSteps

if TYPE_CHECKING:
    from collections.abc import Sequence

    from bookreviver.core.book import Book
    from bookreviver.core.plugins import BookStep
    from bookreviver.domain.books import BookRecord
    from bookreviver.domain.ids import PageId, RecipeId
    from bookreviver.domain.metadata import MetadataMap
    from bookreviver.domain.recipes import Recipe, Step
    from bookreviver.domain.stages import Stage
    from bookreviver.ports.persistence import BookRepositories
    from bookreviver.services.recipes import RecipeBook

NO_MEASURING_STEP: str = 'No recipe of the stage has a step that measures the book to write the measures into.'
MEASURE_OUTDATED: str = (
    'A recipe was changed or deleted while the book was measured, so nothing was written. Measure the book again.'
)


@frozen(kw_only=True)
class _Holder:
    """A step of a recipe whose plugin reads the book, which a measure writes into.

    :ivar recipe: The recipe as it was read.
    :ivar position: Place of the step among the steps of the recipe.
    :ivar book_step: The half of the plugin of the step that reads the book.
    """

    recipe: Recipe
    position: int
    book_step: BookStep

    @property
    def step(self) -> Step:
        """The step of the recipe the measure writes into."""
        return self.recipe.steps[self.position]


class BookMeasure:
    """Asks the steps that read the whole book what they found, and writes it into the recipes that hold them."""

    def __init__(self, *, recipes: RecipeBook) -> None:
        """Work over the ports of one job.

        :param recipes: The recipes of the book, which supply the recipes of a stage, rewrite them, and find the steps
                        whose plugin reads the book.
        :type recipes: RecipeBook
        """
        self._recipes = recipes

    async def run(self, book: Book, stage: Stage) -> None:
        """Measure the pages of the book for a stage and write the result into the parameters of its steps that read it.

        The job reads and computes with no change open, since the results of the pages take long to read, and writes
        in one short ``Book.change`` that reads the recipes again. A recipe that was changed meanwhile, which a user
        may have done by hand while the pages were measured, is left as it is and nothing is written.

        :param book: The open book whose pages are measured.
        :type book: Book
        :param stage: The stage whose steps that read the book are measured.
        :type stage: Stage
        :raises ConflictError: If no recipe of the stage has a step that reads the book, the step has no result on any
                               page yet, or a recipe was changed or deleted while the pages were measured.
        :raises InvalidParametersError: If what was measured does not fit the bounds of the step.
        """
        holders = await self._holders(book, stage)
        if not holders:
            raise ConflictError(NO_MEASURING_STEP)
        measured = await book.read(lambda repos: self._measured(BookContent(repos), holders))

        def work(repos: BookRepositories, _book_record: BookRecord) -> None:
            """Write the measured steps into the recipes that were not changed since they were read.

            :param repos: Repositories of the transaction.
            :type repos: BookRepositories
            :param _book_record: The record of the book as the change finds it, which the writing does not read.
            :type _book_record: BookRecord
            :raises ConflictError: If a recipe was changed or deleted while the pages were measured.
            :raises InvalidParametersError: If what was measured does not fit the bounds of the step.
            """
            # The steps were measured from the recipes as they were read, so a recipe saved or deleted since is not
            # written over
            stored = {recipe.id: recipe.updated_at for recipe in repos.recipes.list_all()}
            if any(stored.get(holder.recipe.id) != holder.recipe.updated_at for holder in holders):
                raise ConflictError(MEASURE_OUTDATED)
            # A recipe with several steps that read the book is written once, with every one of them measured
            recipes = {holder.recipe.id: holder.recipe for holder in holders}
            steps = {recipe_id: list(recipe.steps) for recipe_id, recipe in recipes.items()}
            for holder, fields in zip(holders, measured, strict=True):
                steps[holder.recipe.id][holder.position] = evolve(holder.step, params={**holder.step.params, **fields})
            for recipe_id, recipe in recipes.items():
                if tuple(steps[recipe_id]) != tuple(recipe.steps):
                    self._write(repos, recipe, steps[recipe_id])

        await book.change(work)

    @staticmethod
    def _measured(content: BookContent, holders: Sequence[_Holder]) -> list[MetadataMap]:
        """Ask each plugin what a measure writes into its steps, the steps of one stage together, in settling order.

        :param content: The book as the transaction of the caller sees it.
        :type content: BookContent
        :param holders: The steps a measure writes into, of one stage, in the order of the steps of each recipe.
        :type holders: Sequence[_Holder]
        :returns: The fields to write over the parameters of each step, in the order of the holders.
        :rtype: list[MetadataMap]
        :raises ConflictError: If a step has no result on any page yet, or two recipes put two of the steps in opposite
                               orders.
        """
        groups: dict[str, list[int]] = {}
        sequences: dict[RecipeId, list[str]] = {}
        for index, holder in enumerate(holders):
            groups.setdefault(holder.step.processor_key, []).append(index)
            sequences.setdefault(holder.recipe.id, []).append(holder.step.processor_key)

        fields: dict[int, MetadataMap] = {}
        given: dict[PageId, MetadataMap] = {}
        for key in BookSteps.settling_order(sequences.values()):
            indexes = groups[key]
            first = holders[indexes[0]]
            answer = first.book_step.measured(
                content, first.recipe.stage, [holders[index].step.params for index in indexes], dict(given)
            )
            fields.update(zip(indexes, answer.steps, strict=True))
            for page_id, data in answer.pages.items():
                given[page_id] = {**given.get(page_id, {}), **data}

        return [fields[index] for index in range(len(holders))]

    async def _holders(self, book: Book, stage: Stage) -> list[_Holder]:
        """Return each recipe of a stage that has a step whose plugin reads the book, with the place of the step in it.

        A stage that no installed plugin of that kind belongs to is not asked for its recipes, and has none.

        :param book: The open book whose recipes are read.
        :type book: Book
        :param stage: The stage whose recipes are read.
        :type stage: Stage
        :returns: The steps a measure writes into, the first of each processor in each recipe.
        :rtype: list[_Holder]
        :raises NotFoundError: If the stage has no recipe.
        """
        if stage not in self._recipes.book_stages():
            return []
        holders: list[_Holder] = []
        for recipe in await self._recipes.recipes(book, stage):
            holders.extend(
                _Holder(recipe=recipe, position=position, book_step=book_step)
                for position, book_step in self._recipes.book_steps_of(recipe)
            )
        return holders

    def _write(self, repos: BookRepositories, recipe: Recipe, steps: Sequence[Step]) -> None:
        """Store the recipe with the measured steps, which leaves the pages it processed stale, for the caller.

        :param repos: Repositories of the transaction the caller runs in.
        :type repos: BookRepositories
        :param recipe: The recipe as it was read.
        :type recipe: Recipe
        :param steps: The steps of the recipe, with the measured parameters.
        :type steps: Sequence[Step]
        :raises InvalidParametersError: If what was measured does not fit the bounds of the step.
        """
        # The steps keep the order they were saved in, whatever mode that was
        self._recipes.rewrite(repos, recipe, RecipeDraft(steps=tuple(steps), order=OrderMode.FREE))
