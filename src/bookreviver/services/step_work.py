"""The steps of a recipe on one page: the chain of them, and the making of the version of each.

``StepChain`` is the steps a run or a preview goes over on a page. It makes the version of each step, each reading the
one before, and asks the book what it gives the step that reads it. ``StepWork`` is one step of it on the page. Before
the step is run its identifier is worked out from everything it depends on, so a version that was made already is found
and used again, and only a step whose parameters, edit or input changed is computed. A page that shows a generated leaf
passes every step unchanged: the version of the step holds the image of its input, flagged as skipped.

A version is stored by two short ``Book.change`` calls, the mark that it is running and then its result, so the viewer
shows the first results while the rest are made, and no transaction is held while the processor computes. Each of them
reads the page again, so a page that was deleted while its steps ran gets nothing written, and the files of a version
whose ``Book.change`` failed are discarded. A version that fails is stored as failed with its reason, so a repeated run
makes it again under the same identifier.

The chain belongs to the ``PageWork`` of its page, which belongs to the ``StageWork`` of its job, and the step to the
chain: the step reaches the book, the runner and the processors through them, and nothing is handed down from call to
call. This module imports ``page_work`` for them, and ``page_work`` never imports this one.
"""

import logging
from datetime import UTC, datetime
from functools import partial
from typing import TYPE_CHECKING

from attrs import evolve, frozen

from bookreviver.core.content import BookContent
from bookreviver.domain.errors import ConflictError, DomainError, NotFoundError
from bookreviver.domain.events import PageVersionReady
from bookreviver.domain.keys import BookKeys
from bookreviver.domain.page_steps import PageStepKey
from bookreviver.domain.processors import ProcessorScope
from bookreviver.domain.spans import SpanAttribute, SpanName, StepOutcome
from bookreviver.domain.versions import PageVersion, VersionData, VersionState
from bookreviver.services.step_params import StepRead
from bookreviver.services.steps import StepRun

if TYPE_CHECKING:
    from collections.abc import Collection, Sequence

    from bookreviver.core.plugins import Processor
    from bookreviver.domain.ids import StepId
    from bookreviver.domain.metadata import MetadataMap
    from bookreviver.domain.page_steps import PageEdit
    from bookreviver.domain.recipes import Step
    from bookreviver.domain.versions import VersionInputs
    from bookreviver.ports.persistence import BookRepositories
    from bookreviver.ports.tracing import Span
    from bookreviver.services.page_work import PageWork
    from bookreviver.services.step_source import StepSource

UNEXPECTED_FAILURE: str = 'The step failed because of an unexpected error. It has been logged.'
SPLIT_NOT_AVAILABLE: str = 'The step {key} splits a scan, so it is the only step of its recipe and cannot be previewed.'
WRONG_OUTPUTS: str = 'The step {key} made {count} outputs, and a step of one page makes one.'

logger = logging.getLogger(__name__)


class StepChain:
    """The steps a run or a preview goes over on one page, which make a version each, every one reading the one before.

    :ivar page_work: The work on the page the steps belong to, through which the book of the job is reached.
    :ivar steps: The steps to make, in order.
    """

    def __init__(self, page_work: PageWork, steps: Sequence[Step]) -> None:
        """Take the steps of a page.

        :param page_work: The work on the page.
        :type page_work: PageWork
        :param steps: The steps a run or a preview goes over.
        :type steps: Sequence[Step]
        """
        self.page_work = page_work
        self.steps = steps

    async def make(self, source: StepSource) -> PageVersion | None:
        """Make the version of each step, each reading the one before, on the scale of the source.

        :param source: What the first step reads, whose scale is the scale of every version made and whose book
                       is laid over the step that takes one.
        :type source: StepSource
        :returns: The version of the last step, or the one that failed, which ends the chain, or None for no step.
        :rtype: PageVersion | None
        :raises DomainError: If a processor is missing or its parameters do not fit.
        """
        version: PageVersion | None = None
        for step in self.steps:
            version = await StepWork(self.page_work, step, source).make()
            # A task is done whether the version was made, found made, or failed, and no transaction is open here
            await self.page_work.work.control.task_done()
            if version.state is not VersionState.READY:
                return version
            source = source.after(version, keeps_text=self.page_work.work.engine.keeps_text(version))
        return version

    async def measure(self, source: StepSource) -> PageVersion | None:
        """Make the steps as they stand, and give the version of the last one.

        The chain is the steps as far as one that reads the book, and the source carries what the book gave the steps
        before it that read the book too.

        :param source: What the first step reads.
        :type source: StepSource
        :returns: The version of the last step on the page, or None when a step failed on the way.
        :rtype: PageVersion | None
        """
        version = await self.make(source)
        return None if version is None or version.state is not VersionState.READY else version

    async def book_of(self, source: StepSource) -> dict[StepId, MetadataMap]:
        """Work out what the book gives the steps that read it, on a page that is run or previewed alone.

        The steps are asked in their order, each once the page was taken as far as it with what the book gave the steps
        before it, since a later step reads what an earlier one made of the book.

        :param source: What the first step reads.
        :type source: StepSource
        :returns: The fields of each step that reads the book with their values, by step, none for a step with no field
                  by the book or when no page has a result of it.
        :rtype: dict[StepId, MetadataMap]
        """
        work, steps, stage = self.page_work.work, self.steps, self.page_work.stage
        fields = work.engine.book_fields(steps)
        books: dict[StepId, MetadataMap] = {each.step.step_id: {} for each in fields if not each.leaves}
        for each in fields:
            if not each.leaves:
                continue
            chain = StepChain(self.page_work, steps[: each.position + 1])
            made = await chain.measure(evolve(source, book=dict(books)))
            fresh = {} if made is None else {self.page_work.page.id: made}
            books[each.step.step_id] = await work.book.read(partial(each.given, stage=stage, fresh=fresh))
        return books

    async def with_book(self, source: StepSource) -> StepSource:
        """Give the source with what the book gives the steps that read it, worked out for this page alone.

        :param source: What the first step reads.
        :type source: StepSource
        :returns: The source the chain of the steps starts from.
        :rtype: StepSource
        """
        return evolve(source, book=await self.book_of(source))


@frozen
class StepWork:
    """One step of a recipe on one page of a run, which finds the version it made before or makes it.

    :ivar page_work: The work on the page the step belongs to, through which it reaches the book of the job.
    :ivar step: The step of the recipe.
    :ivar source: What the step reads.
    """

    page_work: PageWork
    step: Step
    source: StepSource

    @property
    def processor(self) -> Processor:
        """The processor of the step, from the catalogue of the job."""
        return self.page_work.work.engine.processors.get(self.step.processor_key)

    @property
    def skipped(self) -> bool:
        """Whether the page is a leaf the program drew, which passes every step unchanged and unmarked."""
        return self.page_work.page.is_leaf

    @property
    def book(self) -> MetadataMap | None:
        """The fields the book gives the step, laid over its parameters, none when the book gives it nothing.

        None for a step that does not read the book, and for a step the chain has not asked the book for yet, as the
        one a page is measured with has not: such a step says nothing of the book in the version it makes or finds.
        """
        book = self.source.book
        if book is None or self.step.step_id not in book or self.page_work.work.engine.book_steps.of(self.step) is None:
            return None
        return dict(book[self.step.step_id])

    async def make(self) -> PageVersion:
        """Make the version of the step, or return the one a run made before from the same inputs.

        :returns: The version, in the state ready or failed.
        :rtype: PageVersion
        :raises NotFoundError: If the processor is not in the catalogue, or the page was deleted.
        :raises InvalidParametersError: If the parameters do not fit the processor.
        :raises ConflictError: If the step is one that splits a scan, which this run cannot apply.
        """
        work = self.page_work.work
        if self.processor.spec.scope is ProcessorScope.SPLIT:
            raise ConflictError(SPLIT_NOT_AVAILABLE.format(key=self.step.processor_key))

        attributes = {
            SpanAttribute.STEP_TYPE: self.step.processor_key,
            SpanAttribute.STEP_SCALE: self.source.scale,
            SpanAttribute.STEP_OUTCOME: StepOutcome.FAILED,
        }

        with work.engine.tracer.span(SpanName.STEP, attributes) as span:
            inputs, edit, existing, step_id = await work.book.read(self._look)
            # A version found made with other fields by the book, or by another step, is written again, so it says
            # what this run gave it and names this step
            if (
                existing is not None
                and existing.state is VersionState.READY
                and self._says(existing)
                and step_id in {None, existing.step_id}
            ):
                span.set_attribute(SpanAttribute.STEP_OUTCOME, StepOutcome.CACHED)
                return existing

            version, cached = await work.book.change(lambda repos, _book_record: self._begin(repos, inputs))
            if cached:
                span.set_attribute(SpanAttribute.STEP_OUTCOME, StepOutcome.CACHED)
                return version

            # Only a step that reads the book runs twice on a page, so only it looks for its first run
            fields = self.processor.spec.book_fields
            measured = await work.book.read(partial(self._measured, inputs=inputs, fields=fields)) if fields else None

            run = StepRun(
                processor_key=self.step.processor_key,
                params=inputs.params,
                input_data=self.source.data,
                image=self.source.image,
                text=self.source.text,
                edit=edit,
                scale=self.source.scale,
                ratio=self.source.ratio,
                side=inputs.side,
                skipped=self.skipped,
                keys=work.keys,
                measured=None if measured is None else measured.data,
            )
            return await self._store(await self._attempt(version, run), span)

    def _look(
        self, repos: BookRepositories
    ) -> tuple[VersionInputs, PageEdit | None, PageVersion | None, StepId | None]:
        """Work out what the step depends on, and find the version an earlier run made of it, from one snapshot.

        The inputs are worked out by ``PageLayers.inputs``, the one rule the freshness of a stage asks as well.

        :param repos: Repositories of the transaction.
        :type repos: BookRepositories
        :returns: What the version depends on, the manual edit of the step on the page, the stored version with that
                  identifier, or None when no run has made it, and the step the version names.
        :rtype: tuple[VersionInputs, PageEdit | None, PageVersion | None, StepId | None]
        :raises InvalidParametersError: If the parameters do not fit the processor.
        """
        page_work, step, source = self.page_work, self.step, self.source
        key = PageStepKey(page_work.page.id, page_work.stage, step.step_id)
        state = None if self.skipped else repos.page_step_states.find(key)
        inputs = page_work.layers.inputs(
            repos,
            step,
            self.processor,
            state,
            StepRead(input_id=source.version_id, scale=source.scale, book=self.book or None),
        )
        edit = None if state is None else state.edit
        return inputs, edit, repos.page_versions.find(inputs.identify()), self._kept_step(repos)

    def _measured(self, repos: BookRepositories, inputs: VersionInputs, fields: Collection[str]) -> PageVersion | None:
        """Find the version the step made of the same input when the book gave it other fields.

        A step that reads the book runs once with the fields the book has not given yet, and again with them, so the
        second run may take what the first measured of the page.

        :param repos: Repositories of the transaction.
        :type repos: BookRepositories
        :param inputs: What the version about to be made depends on.
        :type inputs: VersionInputs
        :param fields: Names of the fields of the parameters the book gives the step.
        :type fields: Collection[str]
        :returns: The version, or None when the page has no such version.
        :rtype: PageVersion | None
        """
        return BookContent(repos).pages.get(self.page_work.page.id).versions.made_but_for(inputs, fields)

    def _says(self, version: PageVersion) -> bool:
        """Tell whether a version says of the book what this step would write, so it is taken as it stands.

        :param version: A version with the identifier the inputs of the step give.
        :type version: PageVersion
        :returns: Whether the step has nothing to say of the book, or the version says the same.
        :rtype: bool
        """
        return self.book is None or version.book == self.book

    def _begin(self, repos: BookRepositories, inputs: VersionInputs) -> tuple[PageVersion, bool]:
        """Mark the version as running, unless another change made it ready meanwhile.

        The earlier steps took time, so the page may be gone and the version may have been made by another change.
        The mark and the comment of a version that is made again stay the ones the user gave it. A version found ready
        keeps the fields the book gave this run, since the same parameters may have come from the recipe before, and
        belongs to this step from now on, since equal work of another step may have made it.

        :param repos: Repositories of the transaction.
        :type repos: BookRepositories
        :param inputs: What the version depends on.
        :type inputs: VersionInputs
        :returns: The version, and whether it was ready already, so nothing is left to run.
        :rtype: tuple[PageVersion, bool]
        :raises NotFoundError: If the page was deleted meanwhile.
        """
        page_work = self.page_work
        repos.pages.get(page_work.page.id)
        found = repos.page_versions.find(inputs.identify())
        step_id = self._kept_step(repos)
        if step_id is None and found is not None:
            # A step the book does not keep leaves the version to the step that named it
            step_id = found.step_id

        if found is not None and found.state is VersionState.READY:
            if not self._says(found) or found.step_id != step_id:
                book = found.book if self._says(found) else self.book
                found = evolve(found, book=book, step_id=step_id)
                repos.page_versions.update(found)
            return found, True

        running = PageVersion(
            id=inputs.identify(),
            page_id=page_work.page.id,
            stage=page_work.stage,
            processor=self.processor.spec.ref,
            step_id=step_id,
            input_id=self.source.version_id,
            params=inputs.params,
            renditions=None,
            state=VersionState.RUNNING,
            scale=self.source.scale,
            edit_hash=inputs.edit_hash,
            created_at=datetime.now(UTC) if found is None else found.created_at,
            mark=None if found is None else found.mark,
            comment='' if found is None else found.comment,
            book=self.book if found is None or self.book is not None else found.book,
        )

        if found is None:
            repos.page_versions.add(running)
        else:
            repos.page_versions.update(running)

        return running, False

    def _kept_step(self, repos: BookRepositories) -> StepId | None:
        """Give the step the version names, which is the step when the book keeps it in the stage of the run.

        A preview may run the steps of a recipe the user has not saved, which the book does not keep, and its version
        then names no step, or keeps the step it named when equal work of a kept step made it.

        :param repos: Repositories of the transaction.
        :type repos: BookRepositories
        :returns: The identifier of the step, or None for a step the book does not keep in the stage.
        :rtype: StepId | None
        """
        step_id = self.step.step_id
        try:
            kept = repos.recipes.stage_of(step_id) is self.page_work.stage
        except NotFoundError:
            kept = False
        return step_id if kept else None

    async def _attempt(self, version: PageVersion, run: StepRun) -> PageVersion:
        """Run the step and store its files, turning what goes wrong into a failed version with its reason.

        :param version: The version being made, in the state running.
        :type version: PageVersion
        :param run: What the step reads.
        :type run: StepRun
        :returns: The version as ready, or as failed with the reason in its data.
        :rtype: PageVersion
        """
        try:
            return await self._execute(version, run)
        except DomainError as error:
            return evolve(version, state=VersionState.FAILED, data={VersionData.ERROR: str(error)})
        except Exception:
            logger.exception('The step %s on page %s failed', run.processor_key, version.page_id)
            return evolve(version, state=VersionState.FAILED, data={VersionData.ERROR: UNEXPECTED_FAILURE})

    async def _execute(self, version: PageVersion, run: StepRun) -> PageVersion:
        """Run the step of a version and store its files.

        :param version: The version being made, in the state running.
        :type version: PageVersion
        :param run: What the step reads.
        :type run: StepRun
        :returns: The version as ready.
        :rtype: PageVersion
        :raises ConflictError: If the step makes more or fewer than one output.
        :raises DomainError: If the step cannot run on its input.
        """
        work = self.page_work.work
        async with work.engine.runner.execute(work.book, run) as result:
            if len(result.outputs) != 1:
                raise ConflictError(WRONG_OUTPUTS.format(key=run.processor_key, count=len(result.outputs)))
            return await work.engine.runner.store(
                work.book, version, result.outputs[0], policy=work.book_record.image_policy, tiles=False
            )

    async def _store(self, made: PageVersion, span: Span) -> PageVersion:
        """Store the result of the step in a change of its own, and tell the browser of a version that is ready.

        The page is read again, so a page deleted while the step ran gets nothing written, and the files the step
        left are discarded when the change fails.

        :param made: The version as the step left it, ready or failed.
        :type made: PageVersion
        :param span: The span of the step, which learns that the step ran.
        :type span: Span
        :returns: The version as stored.
        :rtype: PageVersion
        :raises NotFoundError: If the page or the version was deleted meanwhile.
        """
        work, page_id = self.page_work.work, self.page_work.page.id

        def store(repos: BookRepositories) -> None:
            """Write the result over the running version, keeping the mark and the comment the user gave meanwhile.

            :param repos: Repositories of the transaction.
            :type repos: BookRepositories
            :raises NotFoundError: If the page or the version was deleted meanwhile.
            """
            repos.pages.get(page_id)
            stored = repos.page_versions.get(made.id)
            repos.page_versions.update(evolve(made, mark=stored.mark, comment=stored.comment))

        try:
            await work.book.change(lambda repos, _book_record: store(repos))
        except Exception:
            await work.engine.runner.discard(work.book, BookKeys.version_directory(made))
            raise
        if made.state is VersionState.READY:
            span.set_attribute(SpanAttribute.STEP_OUTCOME, StepOutcome.RAN)
            await work.book.events.publish(PageVersionReady(version=made))
        return made
