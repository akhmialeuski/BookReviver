"""Whether the current version of a stage on a page is still the one its inputs give, worked out from the inputs alone.

A version is named by the hash of everything it was made from (``VersionInputs.identify``), and a run finds the version
it made before by that hash. So the question whether the result of a stage is up to date is the question whether the
hash of what the stage would read now is the identifier of its current version. ``StageFreshness`` asks it for the
records of a transaction: from the current input of the stage on the page, it works out the identifier of each step of
the recipe of the kind of the page, by ``PageLayers.inputs``, the rule the run itself makes them by, and compares the
last one with the current version of the record. Whatever a change touches, the input of the stage, the recipe, the
settings of the page, of its group or its side, its place in the book, its edits, its kind or the version of a
processor, the hash follows, and a page whose inputs went back to what they were is up to date again.

What the book gives a step that reads it, the fields its parameters leave to the book, depends on the other pages and
is not worked out again here: those fields are the ones the version of the step on the way to the current version says
the book gave it, so a change of another page leaves the page as it was, which is what a stored mark did as well. They
are laid over every step that reads the book, as a run lays them. The page split reads the
scan of the page, so its first step reads no version, and a step that makes a page of each half of the scan makes them
by what the left half keeps for it, which ``PageLayers.half_inputs`` works out for the split and for this module
alike. A stage done by hand has no recipe to work out, and a record whose processor is not installed cannot be worked
out, so both are taken as they stand. A record that failed stays failed: its freshness is not asked.

The reads are synchronous and go through the repositories of the caller, a fixed number of queries for any number of
records: the pages, the order of the book, the values of its parts, the recipes, the states of the steps and the inputs
of each stage, and the versions on the way to the step that reads the book, a level at a time.
"""

import json
from typing import TYPE_CHECKING

from attrs import evolve

from bookreviver.core.content import BookContent
from bookreviver.domain.errors import InvalidParametersError, NotFoundError
from bookreviver.domain.ids import PageVersionId
from bookreviver.domain.page_steps import PageStepKey
from bookreviver.domain.pages import Page
from bookreviver.domain.processors import ProcessorScope
from bookreviver.domain.stages import Stage, StageState
from bookreviver.services.book_steps import BookSteps
from bookreviver.services.step_params import PageLayers, StepRead

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from bookreviver.core.plugins import Processor, ProcessorCatalog
    from bookreviver.domain.ids import PageId, RecipeId, ScanId, StepId
    from bookreviver.domain.metadata import MetadataMap
    from bookreviver.domain.page_steps import PageStepState
    from bookreviver.domain.recipes import Recipe, RecipeKind, Step
    from bookreviver.domain.stages import PageStage, PageStageKey
    from bookreviver.domain.step_values import StepValues
    from bookreviver.domain.versions import PageVersion
    from bookreviver.ports.persistence import BookRepositories

# A record of a stage and a step of its recipe that reads the book
type ChainKey = tuple[PageStageKey, StepId]


class StageFreshness:
    """Works out whether stage records are up to date from the inputs of their stages, built by ``StageRuns``.

    :ivar processors: The processors the application can run, with the versions installed.
    :ivar book_steps: The halves of the plugins that read the book, by step.
    """

    def __init__(self, *, processors: ProcessorCatalog) -> None:
        """Work with the processors of the application.

        :param processors: The processors the application can run, with the versions installed.
        :type processors: ProcessorCatalog
        """
        self.processors = processors
        self.book_steps = BookSteps(processors)

    def stale(self, repos: BookRepositories, records: Sequence[PageStage]) -> set[PageStageKey]:
        """Find the records whose current version is not the one the inputs of their stage give now.

        :param repos: Repositories of the transaction the caller runs in, which are only read.
        :type repos: BookRepositories
        :param records: Records read in that transaction.
        :type records: Sequence[PageStage]
        :returns: The keys of the records that are out of date. A record that failed is never among them.
        :rtype: set[PageStageKey]
        """
        return FreshnessWork(self, repos, records).stale()

    def expected(self, repos: BookRepositories, records: Sequence[PageStage]) -> dict[PageStageKey, PageVersionId]:
        """Work out the identifier the current version of each record would have if its stage ran now.

        :param repos: Repositories of the transaction the caller runs in, which are only read.
        :type repos: BookRepositories
        :param records: Records read in that transaction.
        :type records: Sequence[PageStage]
        :returns: The identifier of each record that can be worked out, which is empty for a stage that would reach no
                  version at all. A record that failed, one of a stage done by hand and one whose processor is not
                  installed are left out.
        :rtype: dict[PageStageKey, PageVersionId]
        """
        return FreshnessWork(self, repos, records).expected()


class FreshnessWork:
    """The freshness of the records of one transaction, over what is read for all of them once.

    :ivar freshness: What the work belongs to, which holds the processors.
    :ivar repos: Repositories of the transaction, which are only read.
    :ivar records: The records to judge, without those whose freshness is not asked.
    """

    def __init__(self, freshness: StageFreshness, repos: BookRepositories, records: Sequence[PageStage]) -> None:
        """Take the records to judge.

        :param freshness: What the work belongs to, which holds the processors and the recipes.
        :type freshness: StageFreshness
        :param repos: Repositories of the transaction, which are only read.
        :type repos: BookRepositories
        :param records: The records to judge.
        :type records: Sequence[PageStage]
        """
        self.freshness = freshness
        self.repos = repos

        self.records = [
            record for record in records if record.state is not StageState.FAILED and not record.stage.manual
        ]

        self._checked: dict[tuple[str, str], MetadataMap] = {}
        self._parts: list[StepValues] | None = None
        self._positions: dict[PageId, int] | None = None

    def stale(self) -> set[PageStageKey]:
        """Judge every record against its current version.

        :returns: The keys of the records that are out of date.
        :rtype: set[PageStageKey]
        """
        expected = self.expected()
        return {
            record.key
            for record in self.records
            if record.key in expected and expected[record.key] != record.head_version_id
        }

    def expected(self) -> dict[PageStageKey, PageVersionId]:
        """Work out what the inputs of every record give now, a stage at a time.

        :returns: The identifier of each record that can be worked out.
        :rtype: dict[PageStageKey, PageVersionId]
        """
        if not self.records:
            return {}
        pages = {page.id: page for page in self.repos.pages.list_by_ids({record.page_id for record in self.records})}
        expected: dict[PageStageKey, PageVersionId] = {}
        for stage in {record.stage for record in self.records}:
            of_stage = [record for record in self.records if record.stage is stage and record.page_id in pages]
            expected.update(StageJudgement(self, stage, of_stage, pages).expected_ids())
        return expected

    def check(self, processor: Processor, params: MetadataMap) -> MetadataMap:
        """Check the parameters of a processor once for every set of them, since most pages share theirs.

        :param processor: The processor.
        :type processor: Processor
        :param params: The parameters laid for a page.
        :type params: MetadataMap
        :returns: The parameters checked, with the defaults filled in.
        :rtype: MetadataMap
        :raises InvalidParametersError: If the parameters do not fit the processor.
        """
        key = (processor.spec.key, json.dumps(params, sort_keys=True, default=str))
        if (checked := self._checked.get(key)) is None:
            checked = self._checked[key] = processor.validate_params(params)
        return checked

    def current(self, recipe: Recipe) -> Recipe:
        """Give a stored recipe with the parameters of each step as its processor writes them now, as a run reads it.

        :param recipe: The recipe as stored.
        :type recipe: Recipe
        :returns: The recipe with the checked parameters of each step it could check.
        :rtype: Recipe
        """
        processors = self.freshness.processors
        return recipe.checked(
            lambda step: evolve(step, params=self.check(processors.get(step.processor_key), step.params))
        )

    def layers(self, page: Page) -> PageLayers:
        """Give the layers of a page over the values of the parts of the book and the order read once.

        :param page: The page.
        :type page: Page
        :returns: The layers of the page.
        :rtype: PageLayers
        """
        if self._parts is None:
            self._parts = list(self.repos.step_values.list_all())
        position = None
        # One record counts the place of its page by one query, and many read the order of the book once
        if len(self.records) > 1:
            if self._positions is None:
                order = self.repos.pages.order().page_ids
                self._positions = {page_id: place + 1 for place, page_id in enumerate(order)}
            position = self._positions.get(page.id)
        return PageLayers(page, parts=self._parts, position=position, check=self.check)


class StageJudgement:
    """The records of one stage, judged against the recipes of the stage and the states of their steps.

    :ivar work: The work of the transaction.
    :ivar stage: The stage.
    :ivar records: The records of the stage.
    :ivar pages: The pages of the records, by identifier.
    :ivar recipes: The recipes of the stage by kind, as a run reads them.
    :ivar inputs: The current input of the stage on each page of the records.
    """

    def __init__(
        self, work: FreshnessWork, stage: Stage, records: Sequence[PageStage], pages: Mapping[PageId, Page]
    ) -> None:
        """Take the records of the stage.

        :param work: The work of the transaction.
        :type work: FreshnessWork
        :param stage: The stage.
        :type stage: Stage
        :param records: The records of the stage, whose pages are among ``pages``.
        :type records: Sequence[PageStage]
        :param pages: The pages of the records, by identifier.
        :type pages: Mapping[PageId, Page]
        """
        self.work = work
        self.stage = stage
        self.records = records
        self.pages = pages

        repos = work.repos
        self.recipes: dict[RecipeKind, Recipe] = {
            recipe.kind: work.current(recipe) for recipe in repos.recipes.list_for_stage(stage)
        }
        self.inputs = BookContent(repos).pages.inputs(stage, [record.page_id for record in records])

        self._states: dict[PageStepKey, PageStepState] = {}
        self._states_read: set[RecipeId] = set()
        self._left_halves: dict[ScanId, Page] | None = None

    def expected_ids(self) -> dict[PageStageKey, PageVersionId]:
        """Work out what the inputs of the records of the stage give now.

        :returns: The identifier of each record that can be worked out.
        :rtype: dict[PageStageKey, PageVersionId]
        """
        chains = BookChains(self)
        expected = {record.key: self.expected(record, chains) for record in self.records}
        return {key: version_id for key, version_id in expected.items() if version_id is not None}

    def expected(self, record: PageStage, chains: BookChains) -> PageVersionId | None:
        """Work out the identifier the current version of a record would have if the stage ran now.

        :param record: The record.
        :type record: PageStage
        :param chains: The versions on the way to the step that reads the book, of the records that have one.
        :type chains: BookChains
        :returns: The identifier, None when it cannot be worked out, or an empty identifier when the stage would not
                  reach a version at all, which is never the current one.
        :rtype: PageVersionId | None
        """
        page = self.pages[record.page_id]
        if (recipe := self.recipes.get(page.recipe_kind)) is None:
            return None

        steps = self.steps(record, recipe)
        source = self.inputs.get(record.page_id)
        # The page split reads the scan of the page, so its first step reads no version
        if not steps or (source is None and self.stage is not Stage.PAGE_SPLIT):
            return PageVersionId('')

        layers = self.work.layers(page)
        input_id: PageVersionId | None = None if source is None else source.id
        try:
            if self.stage is Stage.PAGE_SPLIT and self._splits(steps[0]):
                return self._of_half(page, recipe, steps[0])
            for step in steps:
                processor = self.work.freshness.processors.get(step.processor_key)
                read = StepRead(input_id=input_id, book=chains.book_of(record, step))
                state = None if page.is_leaf else self.state(page.id, recipe, step)
                input_id = layers.inputs(self.work.repos, step, processor, state, read).identify()
        except NotFoundError:
            return None
        except InvalidParametersError:
            return PageVersionId('')

        return input_id

    def _splits(self, step: Step) -> bool:
        """Tell whether a step of the page split makes a page of each half of the scan.

        :param step: The first step of the recipe that is on.
        :type step: Step
        :returns: Whether the processor of the step is of the scope ``split``.
        :rtype: bool
        :raises NotFoundError: If the processor of the step is not in the catalogue.
        """
        return self.work.freshness.processors.get(step.processor_key).spec.scope is ProcessorScope.SPLIT

    def _of_half(self, page: Page, recipe: Recipe, step: Step) -> PageVersionId | None:
        """Work out the identifier of the version the split of a scan makes of the half a page is.

        Both halves are made by what the left half keeps for the step, so the left half of the scan is read for a right
        one: the halves of every scan of the book once for many records, and those of its scan for one.

        :param page: The page, either half of its scan.
        :type page: Page
        :param recipe: The recipe of the kind of the page.
        :type recipe: Recipe
        :param step: The step that splits.
        :type step: Step
        :returns: The identifier, or None for a page that has no scan or whose left half is gone.
        :rtype: PageVersionId | None
        :raises NotFoundError: If the processor of the step is not in the catalogue.
        :raises InvalidParametersError: If the parameters do not fit the processor.
        """
        if page.scan_id is None:
            return None
        left: Page | None = page
        if page.slot != Page.LEFT_HALF:
            if self._left_halves is None:
                pages = self.work.repos.pages
                book = pages.list_all() if len(self.records) > 1 else pages.list_for_scan(page.scan_id)
                self._left_halves = {
                    each.scan_id: each for each in book if each.scan_id is not None and each.slot == Page.LEFT_HALF
                }
            left = self._left_halves.get(page.scan_id)
        if left is None:
            return None
        processor = self.work.freshness.processors.get(step.processor_key)
        if left.id in self.pages:
            state = self.state(left.id, recipe, step)
        else:
            # The left half of a right one that is judged alone is no page of the records, so it is read by itself
            state = self.work.repos.page_step_states.find(PageStepKey(left.id, self.stage, step.step_id))
        return self.work.layers(left).half_inputs(self.work.repos, step, processor, state, page.id).identify()

    def steps(self, record: PageStage, recipe: Recipe) -> tuple[Step, ...]:
        """Give the steps a run of the recipe made the current version of a record by.

        :param record: The record.
        :type record: PageStage
        :param recipe: The recipe of the kind of the page.
        :type recipe: Recipe
        :returns: The steps that are on, up to the one the record stopped at.
        :rtype: tuple[Step, ...]
        """
        return tuple(step for _, step in recipe.indexed_steps_through(record.through_step_id))

    def state(self, page_id: PageId, recipe: Recipe, step: Step) -> PageStepState | None:
        """Give what a page keeps for a step, reading the states of every step of the recipe once.

        :param page_id: The page.
        :type page_id: PageId
        :param recipe: The recipe of the step.
        :type recipe: Recipe
        :param step: The step.
        :type step: Step
        :returns: The state, or None for a page that keeps nothing for the step.
        :rtype: PageStepState | None
        """
        if recipe.id not in self._states_read:
            self._states_read.add(recipe.id)
            page_ids = [record.page_id for record in self.records]
            for each in recipe.steps:
                for state in self.work.repos.page_step_states.list_for_step(page_ids, self.stage, each.step_id):
                    self._states[PageStepKey(state.page_id, state.stage, state.step_id)] = state
        return self._states.get(PageStepKey(page_id, self.stage, step.step_id))


class BookChains:
    """What the book gave the steps that read it when the current versions of the records of a stage were made."""

    def __init__(self, judgement: StageJudgement) -> None:
        """Read the versions of the records whose recipe has a step that reads the book, a level at a time.

        :param judgement: The records of the stage.
        :type judgement: StageJudgement
        """
        self._judgement = judgement
        # The steps that read the book among the steps of each record that has one, the first of each processor
        self._reading: dict[ChainKey, Step] = {}
        # The version each of those steps made on the way to the current version of its record
        self._made: dict[ChainKey, PageVersion] = {}
        # What the book gives each of those steps, worked out once
        self._given: dict[ChainKey, MetadataMap] = {}
        self._walk(self._starts())

    def _starts(self) -> dict[ChainKey, tuple[PageVersionId, int]]:
        """Find the steps that read the book of each record, with how many versions back from the current one each is.

        :returns: The current version of the record of each such step and the number of versions to walk back.
        :rtype: dict[ChainKey, tuple[PageVersionId, int]]
        """
        judgement = self._judgement
        book_steps = judgement.work.freshness.book_steps
        starts: dict[ChainKey, tuple[PageVersionId, int]] = {}

        for record in judgement.records:
            recipe = judgement.recipes.get(judgement.pages[record.page_id].recipe_kind)
            steps = () if recipe is None else judgement.steps(record, recipe)
            if record.head_version_id is None:
                continue

            for place, step, _ in book_steps.first_of_each(enumerate(steps)):
                key = (record.key, step.step_id)
                self._reading[key] = step
                starts[key] = (record.head_version_id, len(steps) - 1 - place)

        return starts

    def _walk(self, current: dict[ChainKey, tuple[PageVersionId, int]]) -> None:
        """Walk back from the current versions, one level of all the chains for each read.

        :param current: The version each chain stands on and the number of versions still to walk back.
        :type current: dict[ChainKey, tuple[PageVersionId, int]]
        """
        while current:
            current = self._level(current)

    def _level(self, current: dict[ChainKey, tuple[PageVersionId, int]]) -> dict[ChainKey, tuple[PageVersionId, int]]:
        """Read one level of the chains, keep the versions of the chains that reached the step, and step the others.

        A chain whose version is gone, or that reaches a base version first, ends with nothing kept.

        :param current: The version each chain stands on and the number of versions still to walk back.
        :type current: dict[ChainKey, tuple[PageVersionId, int]]
        :returns: The chains that go on, each standing on the version before.
        :rtype: dict[ChainKey, tuple[PageVersionId, int]]
        """
        ids = {version_id for version_id, _ in current.values()}
        versions = {version.id: version for version in self._judgement.work.repos.page_versions.list_by_ids(ids)}
        following: dict[ChainKey, tuple[PageVersionId, int]] = {}
        for key, (version_id, back) in current.items():
            version = versions.get(version_id)
            if version is not None and back == 0:
                self._made[key] = version
            elif version is not None and version.input_id is not None:
                following[key] = (version.input_id, back - 1)
        return following

    def book_of(self, record: PageStage, step: Step) -> MetadataMap | None:
        """Give what the book gives a step of a record, as a run lays it over every step that reads the book.

        :param record: The record.
        :type record: PageStage
        :param step: The step.
        :type step: Step
        :returns: The fields with their values, or None for a step that does not read the book or is given nothing.
        :rtype: MetadataMap | None
        :raises NotFoundError: If the processor of the step is not installed.
        """
        key = (record.key, step.step_id)
        if key not in self._reading:
            return None
        if (given := self._given.get(key)) is None:
            given = self._given[key] = self._gave(key)
        return given or None

    def _gave(self, key: ChainKey) -> MetadataMap:
        """Work out what the book gave a step of a record when the version on the way to its current one was made.

        A run asks the book for the fields the parameters of a step that reads the book leave to it, which the value 0,
        an empty text or an empty list does. The values are not worked out again: they are the ones the version says the
        book gave, so a field the recipe gave when the version was made and leaves to the book now has no value, and the
        version the inputs give is not the current one. A version made before it kept what the book gave says nothing,
        and every field left to the book now is taken from its parameters.

        :param key: The record and the step.
        :type key: ChainKey
        :returns: The fields the step leaves to the book now, with the values the book gave, none when the step leaves
                  nothing or its version is gone.
        :rtype: MetadataMap
        :raises NotFoundError: If the processor of the step is not installed.
        """
        work = self._judgement.work
        step, made = self._reading[key], self._made.get(key)
        book_step = work.freshness.book_steps.of(step)
        if made is None or book_step is None:
            return {}

        processor = work.freshness.processors.get(step.processor_key)
        params = work.check(processor, step.params)
        if not book_step.leaves_to_book(params):
            return {}

        gave = made.params if made.book is None else made.book
        return {name: gave[name] for name in processor.spec.book_fields if name in gave and not params.get(name)}
