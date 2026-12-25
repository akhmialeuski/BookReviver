"""Use cases of the processing framework a request makes: recipes, runs, previews and page versions.

A stage has one recipe for each kind of page, and a page is processed by the recipe of its kind. The use cases here
change a recipe, which writes rows in one ``Book.change`` and leaves the pages it affects stale, or start a job: heavy
work, a run, a preview, a cut of tiles, a collection or a measure of the book, or the choice of the current version of
a stage, which waits behind the jobs that may read the versions. Starting one records a job with its parameters,
queues it and answers at once, since a request handler never blocks on CPU-bound
work. A use case that starts heavy work holds no transaction itself: it finds the recipes, which opens a ``Book.change``
of its own when the stage has none, and then the job starter records the job in a ``change`` of its own. Neither runs
a processor. The workers do, through ``ProcessingJobs``, and the files of a step are written by ``StepRunner``.

Editing a recipe does not process any page again. It leaves the stage stale on every page whose result the new steps
would not make, and the user starts the run. The one recipe of each kind of a stage is kept by the database with a
unique key. The type of a step is replaced by an operation of its own, which ``StepTypes`` does, and never by saving
the steps of a recipe.

Versions are not deleted when they stop being current, so going back to earlier parameters stays possible. The job
``collect-versions``, which a run queues when it ends and the owner of the book starts by hand, deletes the ones that
are no longer current and that nothing needs, with their files and the rows that describe them, so no row is left
without its picture. A preview goes only once it is old.
"""

from typing import TYPE_CHECKING

from bookreviver.core.content import BookContent
from bookreviver.core.pages import BookPage
from bookreviver.domain.errors import ConflictError, DomainError, InvalidParametersError, NotFoundError
from bookreviver.domain.jobs import (
    JobEnd,
    JobKind,
    JobState,
    StageMeasure,
    StageRun,
    StepPreview,
    TileCut,
    VersionChoice,
)
from bookreviver.domain.keys import BookKeys
from bookreviver.domain.pages import RecipeKind
from bookreviver.domain.recipes import OrderMode
from bookreviver.domain.runs import RunMode
from bookreviver.domain.slices import Slice
from bookreviver.domain.stages import PageStageKey, Stage
from bookreviver.domain.version_chains import stage_depths, step_places, versions_of_step
from bookreviver.domain.versions import CollectionReport, VersionScale, VersionState
from bookreviver.services.run_plans import RunPlan
from bookreviver.services.step_types import StepTypes

if TYPE_CHECKING:
    from collections.abc import Sequence

    from bookreviver.core.book import Book
    from bookreviver.core.plugins import ProcessorCatalog
    from bookreviver.domain.accounts import Actor
    from bookreviver.domain.books import BookRecord
    from bookreviver.domain.geometry import Point
    from bookreviver.domain.ids import PageId, PageVersionId, SourceId, StepId
    from bookreviver.domain.jobs import Job
    from bookreviver.domain.pages import Page
    from bookreviver.domain.processors import ProcessorSpec
    from bookreviver.domain.recipes import Recipe, RecipeDraft, RecipeKey
    from bookreviver.domain.slices import SliceRequest
    from bookreviver.domain.stages import PageStage
    from bookreviver.domain.versions import PageVersion, VersionFilter
    from bookreviver.ports.persistence import BookRepositories
    from bookreviver.ports.runtime import JobControl
    from bookreviver.services.job_starter import JobStarter
    from bookreviver.services.model_installs import ModelInstalls
    from bookreviver.services.recipes import RecipeBook
    from bookreviver.services.stage_records import StageRecords

NOT_CHOOSABLE: str = 'The version {version_id} cannot be made the current one: {reason}.'
NOT_READY: str = 'it is not ready'
NOT_FULL: str = 'it is a preview'
OTHER_STAGE: str = 'it belongs to another stage'
NO_IMAGE: str = 'The version {version_id} has no image.'
NEEDS_CONFIRMATION: str = (
    'The mode {mode} takes the work of {pages} pages away, which the run does only when it is confirmed.'
)
STEP_NEEDS_STAGE: str = 'The versions of a step are listed with the stage of the step.'
NO_STEP_TO_RUN_THROUGH: str = (
    'The step {step_id} is in no recipe of the pages of the run, or it and every step before it are switched off in '
    'the recipe for {names}.'
)
# Separates the names of the recipes in the text of an error
NAME_SEPARATOR: str = ', '


class ProcessingService:
    """Recipes, runs, previews and page versions of the acting account's books."""

    def __init__(
        self,
        *,
        processors: ProcessorCatalog,
        recipes: RecipeBook,
        records: StageRecords,
        starter: JobStarter,
        models: ModelInstalls,
    ) -> None:
        """Work on the book of each request.

        :param processors: The processors the application can run.
        :type processors: ProcessorCatalog
        :param recipes: The recipes of the book and the check of their steps.
        :type recipes: RecipeBook
        :param records: Writer of the stage records.
        :type records: StageRecords
        :param starter: Putter of new jobs on the queue of a book.
        :type starter: JobStarter
        :param models: Installer of the models a step chooses, whose job this service runs.
        :type models: ModelInstalls
        """
        self._processors = processors
        self._recipes = recipes
        self._records = records
        self._starter = starter
        self._types = StepTypes(recipes=recipes, records=records)
        self._models = models

    def processors(self) -> Sequence[ProcessorSpec]:
        """List what every processor of the catalogue says about itself.

        :returns: The specs, by key.
        :rtype: Sequence[ProcessorSpec]
        """
        return self._processors.specs()

    async def recipes(self, book: Book, stage: Stage, request: SliceRequest) -> Slice[Recipe]:
        """List the recipes of a stage, one for each kind of page, creating them the first time the stage is asked for.

        :param book: The open book.
        :type book: Book
        :param stage: The stage.
        :type stage: Stage
        :param request: Offset and limit of the window.
        :type request: SliceRequest
        :returns: The recipes of the window in the order of the kinds, and the number of all the stage's recipes.
        :rtype: Slice[Recipe]
        :raises NotFoundError: If the stage has no recipe.
        """
        recipes = await self._recipes.recipes(book, stage)
        return Slice(items=recipes[request.offset : request.offset + request.limit], total=len(recipes))

    async def save_recipe(self, book: Book, key: RecipeKey, draft: RecipeDraft) -> Recipe:
        """Replace the steps of a recipe of a stage, which leaves the pages it processed stale, in one transaction.

        It opens a ``Book.change`` of its own, in which the ownership and the recipe are read and
        written together. The browser is told after the transaction.

        :param book: The open book.
        :type book: Book
        :param key: The stage the request names and the identifier of the recipe, which must belong to that stage.
        :type key: RecipeKey
        :param draft: New steps, which are checked against their processors and their order.
        :type draft: RecipeDraft
        :returns: The recipe as stored.
        :rtype: Recipe
        :raises NotFoundError: If the book has no such recipe of the stage.
        :raises InvalidParametersError: If a step does not fit its processor, or in the usual order a step stands
                                        off a required place or a step every recipe of the stage keeps is missing.
        """

        def work(repos: BookRepositories, _book_record: BookRecord) -> Recipe:
            """Store the new steps of the recipe, which leaves the pages it processed stale.

            :param repos: Repositories of the transaction.
            :type repos: BookRepositories
            :param _book_record: The record of the book as the change finds it.
            :type _book_record: BookRecord
            :returns: The recipe as stored.
            :rtype: Recipe
            :raises NotFoundError: If the book has no such recipe of the stage.
            :raises InvalidParametersError: If a step does not fit its processor, or in the usual order a step stands
                                            off a required place or a step every recipe of the stage keeps is
                                            missing.
            """
            recipe = self._recipes.get(repos, key.recipe_id, stage=key.stage)
            return self._recipes.rewrite(repos, recipe, draft)

        return await book.change(work)

    async def replace_step_type(
        self, book: Book, step_id: StepId, processor_key: str, order: OrderMode
    ) -> Sequence[Recipe]:
        """Give a step another type in every recipe of its stage that holds it, in one transaction.

        The step keeps its identifier and its place. Each recipe keeps the parameters of the earlier type and runs the
        step with those it kept for the new type, or the defaults of its processor. What the pages keep for the earlier
        type stays, unread, and comes back with it. The history of every page that keeps a setting or an edit of the
        step under either type gains the replacement, one batch, and the pages that run the step read stale. A
        type that is the one the step has changes nothing.

        :param book: The open book.
        :type book: Book
        :param step_id: The step, which is unique in the book and so names its stage.
        :type step_id: StepId
        :param processor_key: Key of the processor of the new type.
        :type processor_key: str
        :param order: Whether the new type is refused where it would stand off a required place, or only warned of.
        :type order: OrderMode
        :returns: The recipes of the stage that hold the step, as stored, in the order of ``list_for_stage``.
        :rtype: Sequence[Recipe]
        :raises NotFoundError: If the book has no such step, or no recipe of its stage holds it.
        :raises InvalidParametersError: If the processor does not exist or belongs to another stage, or in the usual
                                        order of a recipe that holds the step would stand off a required place or take
                                        the place of the step every recipe of the stage keeps.
        """

        def work(repos: BookRepositories, _book_record: BookRecord) -> list[Recipe]:
            """Replace the type of the step and keep it in the histories, which leaves the pages that run it stale.

            :param repos: Repositories of the transaction.
            :type repos: BookRepositories
            :param _book_record: The record of the book as the change finds it.
            :type _book_record: BookRecord
            :returns: The recipes of the stage that hold the step, as stored.
            :rtype: list[Recipe]
            :raises NotFoundError: If the book has no such step, or no recipe of its stage holds it.
            :raises InvalidParametersError: If the new type does not fit the recipes that hold the step.
            """
            stage = repos.recipes.stage_of(step_id)
            self._types.open(repos, stage, step_id).replace(processor_key, order)
            return [recipe for recipe in repos.recipes.list_for_stage(stage) if recipe.holds(step_id)]

        return await book.change(work)

    async def start_run(self, book: Book, stage: Stage, run: StageRun, *, asker: Actor) -> Job:
        """Record a job that runs a stage over some pages, each by the recipe of its kind, and queue it.

        :param book: The open book.
        :type book: Book
        :param stage: The stage.
        :type stage: Stage
        :param run: The pages and the mode, with the stage the request names.
        :type run: StageRun
        :param asker: The account that asks for the run, the owner of the job, whose keys of the providers its steps
                      send.
        :type asker: Actor
        :returns: The queued job; a preview of the book that is queued or running is cancelled for it.
        :rtype: Job
        :raises NotFoundError: If the book has no such page, or the stage has no recipe.
        :raises ConflictError: If the run goes through a step that no recipe of its pages holds, or that a recipe holds
                               with every step up to it switched off, or its mode takes the work of pages away and it
                               is not confirmed. The pages of a recipe that does not hold the step run every step.
        """

        def check(repos: BookRepositories) -> None:
            """Require, for a run over chosen pages, every one of the pages in the book.

            :param repos: Repositories of the transaction that reads the recipes.
            :type repos: BookRepositories
            :raises NotFoundError: If a page is not in the book.
            """
            if (page_ids := run.page_ids) is not None:
                repos.pages.list_by_ids(page_ids)

        await self._recipes.recipes(book, stage, checking=check)
        if (step_id := run.through_step_id) is not None:
            planned = {recipe.id: recipe for recipe in (await self._plan(book, run).recipes()).values()}
            holding = [recipe for recipe in planned.values() if recipe.holds(step_id)]
            refused = [recipe for recipe in holding if not recipe.indexed_steps_through(step_id)]
            if refused or (planned and not holding):
                names = NAME_SEPARATOR.join(recipe.kind.label for recipe in refused or planned.values())
                raise ConflictError(NO_STEP_TO_RUN_THROUGH.format(step_id=step_id, names=names))
        if run.mode is not RunMode.KEEP and not run.confirm_overwrite:
            affected = (await self._plan(book, run).impact()).affected
            if affected:
                raise ConflictError(NEEDS_CONFIRMATION.format(mode=run.mode.label, pages=affected))
        return await self._starter.enqueue(book, JobKind.RUN_STAGE, run, owner=asker.account_id)

    async def split_imported(self, book: Book, source_ids: Sequence[SourceId]) -> Job | None:
        """Queue a run of the page split on the pages of imported sources, when the recipe splits them without the user.

        The pages of an import are text until their content is detected, so the recipe of text pages decides. A book
        whose recipe was chosen by hand is left as it is, since the user can run the stage. The split follows from the
        job that imported the sources, so it runs before what the user queued while that job ran.

        :param book: The open book.
        :type book: Book
        :param source_ids: The imported sources, in book order.
        :type source_ids: Sequence[SourceId]
        :returns: The queued run, or None when the first step of the recipe waits for the user or the sources gave no
                  page.
        :rtype: Job | None
        :raises DomainError: If the recipe of the page split cannot be read.
        """
        steps = (await self._recipes.of_kind(book, Stage.PAGE_SPLIT, RecipeKind.TEXT)).enabled_steps
        if not steps or not self._recipes.unattended(steps[0]):
            return None
        pages = await book.read(
            lambda repos: [page.id for source_id in source_ids for page in repos.pages.list_for_source(source_id)],
        )
        if not pages:
            return None
        return await self._starter.enqueue(
            book, JobKind.RUN_STAGE, StageRun(stage=Stage.PAGE_SPLIT, page_ids=tuple(pages)), next_up=True
        )

    def _plan(self, book: Book, run: StageRun) -> RunPlan:
        """Plan a run over the book.

        :param book: The open book.
        :type book: Book
        :param run: The run.
        :type run: StageRun
        :returns: The pages and recipes of the run.
        :rtype: RunPlan
        """
        return RunPlan(recipes=self._recipes, book=book, run=run)

    async def start_measure(self, book: Book, stage: Stage) -> Job:
        """Record a job that measures the book for the steps of a stage that read the book, and queue it.

        :param book: The open book.
        :type book: Book
        :param stage: The stage whose steps the measure writes into.
        :type stage: Stage
        :returns: The queued job; a preview of the book that is queued or running is cancelled for it.
        :rtype: Job
        :raises NotFoundError: If the stage has no recipe.
        """
        await self._recipes.recipes(book, stage)
        return await self._starter.enqueue(book, JobKind.MEASURE_BOOK, StageMeasure(stage=stage))

    async def start_preview(self, book: Book, preview: StepPreview, *, asker: Actor) -> Job:
        """Record a job that previews the steps of a form on a page, and queue it.

        :param book: The open book.
        :type book: Book
        :param preview: The page, the stage, the steps of the form and the step the result is wanted of.
        :type preview: StepPreview
        :param asker: The account that asks for the preview, the owner of the job, whose keys of the providers its
                      steps send.
        :type asker: Actor
        :returns: The queued job.
        :rtype: Job
        :raises NotFoundError: If the book has no such page.
        :raises InvalidParametersError: If a step does not fit its processor.
        """
        await book.read(lambda repos: repos.pages.get(preview.page_id))
        checked = StepPreview(
            page_id=preview.page_id,
            stage=preview.stage,
            # A preview only draws, so an order the user may still be arranging is not refused
            steps=self._recipes.check(preview.stage, preview.steps, order=OrderMode.FREE),
            step_index=preview.step_index,
        )
        return await self._starter.enqueue(book, JobKind.PREVIEW_STEP, checked, owner=asker.account_id)

    async def page_stages(self, book: Book, page_id: PageId, request: SliceRequest) -> Slice[PageStage]:
        """List the current version and the state of every stage a page has been through, in the order of the book.

        :param book: The open book.
        :type book: Book
        :param page_id: Identifier of the page.
        :type page_id: PageId
        :param request: Offset and limit of the window.
        :type request: SliceRequest
        :returns: The records of the window and the number of all the page's records.
        :rtype: Slice[PageStage]
        :raises NotFoundError: If the book has no such page.
        """

        def work(repos: BookRepositories) -> Sequence[PageStage]:
            """Read the records of the page from one snapshot.

            :param repos: Repositories of the transaction.
            :type repos: BookRepositories
            :returns: Every record of the page, in the order the book puts its stages in.
            :rtype: Sequence[PageStage]
            :raises NotFoundError: If the book has no such page.
            """
            repos.pages.get(page_id)
            order = repos.book_record.get().stage_order
            return sorted(repos.page_stages.list_for_page(page_id), key=lambda record: order.position(record.stage))

        records = await book.read(work)
        return Slice(items=records[request.offset : request.offset + request.limit], total=len(records))

    async def choose_version(self, book: Book, page_id: PageId, stage: Stage, version_id: PageVersionId) -> Job:
        """Queue a job that makes a version the current one of a stage of a page, behind the jobs the book has.

        The version must be ready, made by a full run of this page in this stage. It is checked first, so a request for
        a version that cannot be chosen queues nothing and cancels nothing. A preview of the book, queued or running,
        is cancelled when the job is put, since the reader asked for the choice and a preview is disposable: the editor
        of a step asks for one by itself.

        :param book: The open book.
        :type book: Book
        :param page_id: Identifier of the page.
        :type page_id: PageId
        :param stage: The stage.
        :type stage: Stage
        :param version_id: Identifier of the version.
        :type version_id: PageVersionId
        :returns: The queued job.
        :rtype: Job
        :raises NotFoundError: If the book has no such page, or the page has no such version.
        :raises ConflictError: If the version is not ready, is a preview, or belongs to another stage.
        """
        await book.read(lambda repos: self._choosable(repos, repos.pages.get(page_id), stage, version_id))
        choice = VersionChoice(key=PageStageKey(page_id, stage), version_id=version_id)
        return await self._starter.enqueue(book, JobKind.CHOOSE_VERSION, choice)

    async def install_model(self, book: Book, job: Job, control: JobControl) -> JobEnd:
        """Run an ``install-model`` job: download the model the job names and report how much of it is done.

        :param book: The book of the queue the job was taken from.
        :type book: Book
        :param job: The running job.
        :type job: Job
        :param control: What the job reports through, and learns of its cancellation from.
        :type control: JobControl
        :returns: How the job ended: failed with the reason when the model cannot be installed, else succeeded.
        :rtype: JobEnd
        :raises JobCancelledError: If the job was cancelled.
        """
        return await self._models.install(book, job, control)

    async def make_current(self, book: Book, job: Job, control: JobControl) -> JobEnd:
        """Run a ``choose-version`` job: make the version current, which leaves the later stages of the page stale.

        The job runs when the jobs put before it have ended, so the version is checked again inside the transaction
        that makes it current, and a version that stopped being choosable meanwhile, or is gone, fails the job with
        nothing written. A version whose tile pyramid is not cut yet gets its cutting put next up, since the viewer
        opens the current version.

        :param book: The book of the queue the job was taken from.
        :type book: Book
        :param job: The running job.
        :type job: Job
        :param control: What the job reports through, and learns of its cancellation from, after its task.
        :type control: JobControl
        :returns: How the job ended: failed with the reason when the version cannot be made current or the job is not
                  valid, else succeeded.
        :rtype: JobEnd
        :raises JobCancelledError: If the job was cancelled while its task ran.
        """
        control.plan(1)
        try:
            choice = job.asked(VersionChoice)
            version = await book.change(lambda repos, _book_record: self._set_head(repos, choice))
        except DomainError as error:
            return JobEnd(state=JobState.FAILED, error=str(error))
        if version.renditions is not None and not version.tiles_ready:
            await self._starter.enqueue_tiles(book, [version.id])
        await control.task_done()
        return JobEnd(state=JobState.SUCCEEDED)

    def _set_head(self, repos: BookRepositories, choice: VersionChoice) -> PageVersion:
        """Check the version of a choice again, and make it the current one of the stage, in the transaction of the job.

        :param repos: Repositories of the transaction.
        :type repos: BookRepositories
        :param choice: The page, the stage and the version.
        :type choice: VersionChoice
        :returns: The version made current.
        :rtype: PageVersion
        :raises NotFoundError: If the book has no such page, or the page has no such version.
        :raises ConflictError: If the version is not ready, is a preview, or belongs to another stage.
        """
        key = choice.key
        version = self._choosable(repos, repos.pages.get(key.page_id), key.stage, choice.version_id)
        previous = repos.page_stages.find(key)
        self._records.set_head(
            repos, key, head_version_id=version.id, recipe_id=None if previous is None else previous.recipe_id
        )
        return version

    async def versions(
        self,
        book: Book,
        page_id: PageId,
        version_filter: VersionFilter,
        request: SliceRequest,
    ) -> Slice[PageVersion]:
        """List the versions of a page, the earliest first, of one stage, step, scale and mark or of all.

        The versions of a step are the ones its place in a recipe of the stage gives: every step that is on stores one
        version that reads the one before, so a version belongs to the step whose processor made it and whose place
        among the steps that are on is the number of versions of its stage the version reads. A step that is switched
        off in every recipe has none.

        :param book: The open book.
        :type book: Book
        :param page_id: Identifier of the page.
        :type page_id: PageId
        :param version_filter: The stage, the step, the scale and the mark to list, each of them or all.
        :type version_filter: VersionFilter
        :param request: Offset and limit of the window.
        :type request: SliceRequest
        :returns: The versions of the window and the number of all that match.
        :rtype: Slice[PageVersion]
        :raises NotFoundError: If the book has no such page, or no recipe of the stage has the step.
        :raises InvalidParametersError: If a step is asked for without its stage.
        """

        def work(repos: BookRepositories) -> Slice[PageVersion]:
            """Read the versions of the page from one snapshot.

            :param repos: Repositories of the transaction.
            :type repos: BookRepositories
            :returns: The versions of the window and the number of all that match.
            :rtype: Slice[PageVersion]
            :raises NotFoundError: If the book has no such page, or no recipe of the
                                   stage has the step.
            :raises InvalidParametersError: If a step is asked for without its stage.
            """
            repos.pages.get(page_id)
            step_id = version_filter.step_id
            if step_id is None:
                return repos.page_versions.list_for_stage(
                    page_id, version_filter.stage, version_filter.scale, request, version_filter.mark
                )
            if version_filter.stage is None:
                raise InvalidParametersError(STEP_NEEDS_STAGE)
            recipes = repos.recipes.list_for_stage(version_filter.stage)
            if not any(step.step_id == step_id for recipe in recipes for step in recipe.steps):
                raise NotFoundError(step_id)
            found = BookContent(repos).pages.get(page_id).versions.all()
            made = versions_of_step(found, version_filter.stage, step_places(recipes, step_id), stage_depths(found))
            matching = [
                version
                for version in found
                if version.id in made
                and (version_filter.scale is None or version.scale is version_filter.scale)
                and (version_filter.mark is None or version.mark is version_filter.mark)
            ]
            return Slice(items=matching[request.offset : request.offset + request.limit], total=len(matching))

        return await book.read(work)

    async def version(self, book: Book, page_id: PageId, version_id: PageVersionId) -> PageVersion:
        """Return one version of a page.

        :param book: The open book.
        :type book: Book
        :param page_id: Identifier of the page.
        :type page_id: PageId
        :param version_id: Identifier of the version.
        :type version_id: PageVersionId
        :returns: The version.
        :rtype: PageVersion
        :raises NotFoundError: If the book has no such page, or the page has no such version.
        """

        def work(repos: BookRepositories) -> PageVersion:
            """Read the version of the page.

            :param repos: Repositories of the transaction.
            :type repos: BookRepositories
            :returns: The version.
            :rtype: PageVersion
            :raises NotFoundError: If the book has no such page, or the page has no
                                   such version.
            """
            return BookContent(repos).pages.get(page_id).versions.get(version_id)

        return await book.read(work)

    async def start_tiles(self, book: Book, page_id: PageId, version_id: PageVersionId) -> Job:
        """Record a job that cuts the tile pyramid of a version, which the viewer asks for when it opens one.

        :param book: The open book.
        :type book: Book
        :param page_id: Identifier of the page.
        :type page_id: PageId
        :param version_id: Identifier of the version.
        :type version_id: PageVersionId
        :returns: The queued job.
        :rtype: Job
        :raises NotFoundError: If the book has no such page, or the page has no such version.
        :raises ConflictError: If the version is not ready, has no image, or is a preview.
        """
        version = await self.version(book, page_id, version_id)
        if version.renditions is None:
            raise ConflictError(NO_IMAGE.format(version_id=version_id))
        if version.state is not VersionState.READY or version.scale is not VersionScale.FULL:
            raise ConflictError(NOT_CHOOSABLE.format(version_id=version_id, reason=NOT_READY))
        return await self._starter.enqueue(book, JobKind.CUT_TILES, TileCut(version_ids=(version_id,)))

    async def collection_report(self, book: Book) -> CollectionReport:
        """Count the versions a collection would delete now and the size of their files, which it changes nothing of.

        :param book: The open book.
        :type book: Book
        :returns: The number of versions and the bytes their files take.
        :rtype: CollectionReport
        """
        collection = self._starter.collection()

        def work(repos: BookRepositories) -> Sequence[PageVersion]:
            """Read the versions a collection would delete from one snapshot.

            :param repos: Repositories of the transaction.
            :type repos: BookRepositories
            :returns: The versions nothing needs.
            :rtype: Sequence[PageVersion]
            """
            return repos.page_versions.collectable(collection.previews_older_than)

        old = await book.read(work)
        sizes = [await book.assets.size_of(BookKeys.version_directory(version)) for version in old]
        return CollectionReport(versions=len(old), size_bytes=sum(sizes))

    async def start_collection(self, book: Book) -> Job:
        """Record a job that deletes the old versions nothing needs, with their files, and queue it.

        :param book: The open book.
        :type book: Book
        :returns: The queued job, which is the collection that was queued already when the book has one.
        :rtype: Job
        """
        return await self._starter.enqueue_collection(book)

    async def map_to_scan(
        self,
        book: Book,
        page_id: PageId,
        version_id: PageVersionId,
        points: Sequence[Point],
    ) -> Sequence[Point]:
        """Map points of the image of a version back to the pixels of the scan, along the chain of its transforms.

        Each version maps a point of its output to its input, and a base version maps it to the scan, which is its
        input.

        :param book: The open book.
        :type book: Book
        :param page_id: Identifier of the page.
        :type page_id: PageId
        :param version_id: Identifier of the version the points lie on.
        :type version_id: PageVersionId
        :param points: Points in the pixels of the image of the version.
        :type points: Sequence[Point]
        :returns: The points in the pixels of the scan, in the same order.
        :rtype: Sequence[Point]
        :raises NotFoundError: If the book has no such page, the page has no such
                               version, or a version of the chain was deleted.
        :raises UnsupportedTransformError: If a version of the chain follows a mesh.
        """

        def work(repos: BookRepositories) -> Sequence[Point]:
            """Follow the chain of the versions from one snapshot, which maps the points through each of them.

            :param repos: Repositories of the transaction.
            :type repos: BookRepositories
            :returns: The points in the pixels of the scan.
            :rtype: Sequence[Point]
            :raises NotFoundError: If the book has no such page, the page has no such
                                   version, or a version of the chain was deleted.
            :raises UnsupportedTransformError: If a version of the chain follows a mesh.
            """
            mapped = list(points)
            for version in BookContent(repos).pages.get(page_id).versions.chain(version_id):
                mapped = [version.transform.to_input(point) for point in mapped]
            return mapped

        return await book.read(work)

    def _choosable(self, repos: BookRepositories, page: Page, stage: Stage, version_id: PageVersionId) -> PageVersion:
        """Return a version of a page, if it can be made the current one of a stage.

        Reads only, so it is called before the transaction that makes the version current, where it refuses a request
        early, and inside that transaction, where it decides.

        :param repos: Repositories of the transaction the caller runs in.
        :type repos: BookRepositories
        :param page: Page of the book, which the version must belong to.
        :type page: Page
        :param stage: The stage.
        :type stage: Stage
        :param version_id: Identifier of the version.
        :type version_id: PageVersionId
        :returns: The version.
        :rtype: PageVersion
        :raises NotFoundError: If the page has no such version.
        :raises ConflictError: If the version is not ready, is a preview, or belongs to another stage.
        """
        version = BookPage(page, repos).versions.get(version_id)
        if (reason := self._why_not_choosable(version, stage)) is not None:
            raise ConflictError(NOT_CHOOSABLE.format(version_id=version_id, reason=reason))
        return version

    @staticmethod
    def _why_not_choosable(version: PageVersion, stage: Stage) -> str | None:
        """Say why a version cannot become the current one of a stage, or None when it can.

        :param version: The version.
        :type version: PageVersion
        :param stage: The stage.
        :type stage: Stage
        :returns: The reason, or None.
        :rtype: str | None
        """
        if version.stage is not stage:
            return OTHER_STAGE
        if version.state is not VersionState.READY:
            return NOT_READY
        if version.scale is not VersionScale.FULL:
            return NOT_FULL
        return None
