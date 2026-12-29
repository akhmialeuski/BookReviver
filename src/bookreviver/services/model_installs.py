"""The models a step reads with when the user chooses one among several, and the job that installs the chosen one.

A processor that is a ``ModelChooser`` lists its models with whether each is ready on this machine for the account that
asks, whose saved keys make the models of their cloud providers ready, and installs one on request. Both may wait on the
disk or the network, so they run in a worker thread. An install is a job on the queue of the book whose step chose the
model: the user asks for it from the settings of that step, and the runs of the stage that need the model wait behind
it, in the order of the queue.
"""

from functools import partial
from typing import TYPE_CHECKING

import anyio.from_thread
import anyio.to_thread

from bookreviver.core.plugins import ModelChooser
from bookreviver.domain.errors import ConflictError, InvalidParametersError, NotFoundError
from bookreviver.domain.jobs import JobEnd, JobKind, JobState, ModelInstall
from bookreviver.services.recipes import step_of_stage

if TYPE_CHECKING:
    from collections.abc import Sequence

    from bookreviver.core.book import Book
    from bookreviver.core.plugins import ProcessorCatalog
    from bookreviver.domain.accounts import Actor
    from bookreviver.domain.ids import StepId
    from bookreviver.domain.jobs import Job
    from bookreviver.domain.processors import ModelChoice
    from bookreviver.domain.recipes import Step
    from bookreviver.ports.persistence import BookRepositories
    from bookreviver.ports.runtime import JobControl
    from bookreviver.services.job_starter import JobStarter
    from bookreviver.services.provider_keys import ProviderKeysService

NO_MODEL_CHOICE: str = 'The processor {key} reads with one model, which bookreviver-models installs.'
# The parts of a download the progress of an install counts in, so a job reports at most once a percent
PROGRESS_STEPS: int = 100


class ModelInstalls:
    """Lists the models of the processors that let a step choose one, and installs the model a step chose."""

    def __init__(self, *, processors: ProcessorCatalog, starter: JobStarter, keys: ProviderKeysService) -> None:
        """Keep the catalogue the processors come from and the starter the install jobs are put on the queue with.

        :param processors: The catalogue of processors.
        :type processors: ProcessorCatalog
        :param starter: The starter of jobs.
        :type starter: JobStarter
        :param keys: The keys of the cloud providers of the accounts, which tell which providers have ready models.
        :type keys: ProviderKeysService
        """
        self._processors = processors
        self._starter = starter
        self._keys = keys

    async def models(self, processor_key: str, actor: Actor) -> Sequence[ModelChoice]:
        """List the models a step of a processor can choose, with whether each is ready on this machine for the account.

        :param processor_key: Key of the processor.
        :type processor_key: str
        :param actor: The account that asks, whose saved keys make the models of their providers ready.
        :type actor: Actor
        :returns: The models, in the order the parameters of the step offer them.
        :rtype: Sequence[ModelChoice]
        :raises NotFoundError: If no processor has the key.
        :raises InvalidParametersError: If the processor reads with one model of its own.
        """
        chooser = self._chooser(processor_key)
        keyed = await self._keys.keyed(actor)
        return await anyio.to_thread.run_sync(chooser.models, keyed)

    async def start(self, book: Book, step_id: StepId) -> Job:
        """Put on the queue of the book a job that installs the model a step of its recipes chose.

        :param book: The open book.
        :type book: Book
        :param step_id: The step, which is unique in the book.
        :type step_id: StepId
        :returns: The queued job.
        :rtype: Job
        :raises NotFoundError: If the book has no such step.
        :raises InvalidParametersError: If the processor of the step reads with one model of its own, or the parameters
                                        of the step are not valid for it.
        """
        step = await book.read(partial(_step, step_id))
        model = self._chooser(step.processor_key).model_of(step.params)
        install = ModelInstall(processor_key=step.processor_key, model=model)
        return await self._starter.enqueue(book, JobKind.INSTALL_MODEL, install)

    async def install(self, book: Book, job: Job, control: JobControl) -> JobEnd:
        """Run an ``install-model`` job: download the model in a worker thread and report how much of it is done.

        The download is one task, so the job reports the bytes inside it, and a cancel stops the download at its next
        report.

        :param book: The book of the queue the job was taken from, which the model is the same for as for every book.
        :type book: Book
        :param job: The running job, which names the processor and the model.
        :type job: Job
        :param control: What the job reports through, and learns of its cancellation from.
        :type control: JobControl
        :returns: How the job ended: failed with the reason when the model cannot be installed, else succeeded.
        :rtype: JobEnd
        :raises JobCancelledError: If the job was cancelled.
        """
        del book
        asked = job.asked(ModelInstall)
        control.plan(1)
        progress = _Progress(control)

        try:
            chooser = self._chooser(asked.processor_key)
            await anyio.to_thread.run_sync(chooser.install_model, asked.model, progress)
        except (ConflictError, NotFoundError, InvalidParametersError) as error:
            return JobEnd(state=JobState.FAILED, error=str(error))

        await control.task_done()
        return JobEnd(state=JobState.SUCCEEDED)

    def _chooser(self, processor_key: str) -> ModelChooser:
        """Find the processor of a key as the chooser of its models.

        :param processor_key: Key of the processor.
        :type processor_key: str
        :returns: The processor.
        :rtype: ModelChooser
        :raises NotFoundError: If no processor has the key.
        :raises InvalidParametersError: If the processor reads with one model of its own.
        """
        processor = self._processors.get(processor_key)
        if not isinstance(processor, ModelChooser):
            raise InvalidParametersError(NO_MODEL_CHOICE.format(key=processor_key))
        return processor


class _Progress:
    """Reports the bytes a download in a worker thread has done to the job on the event loop, once a percent."""

    def __init__(self, control: JobControl) -> None:
        """Keep the control of the job.

        :param control: What the job reports through.
        :type control: JobControl
        """
        self._control = control
        self._reported = -1

    def __call__(self, done: int, total: int) -> None:
        """Report the progress when it reached a new percent, from the worker thread of the download.

        :param done: Bytes done.
        :type done: int
        :param total: Bytes in all, zero while unknown.
        :type total: int
        :raises JobCancelledError: If the job was cancelled, which stops the download.
        """
        if total <= 0:
            return
        part = min(done, total) * PROGRESS_STEPS // total
        if part == self._reported:
            return
        self._reported = part
        anyio.from_thread.run(partial(self._control.report, done=part, total=PROGRESS_STEPS))


def _step(step_id: StepId, repos: BookRepositories) -> Step:
    """Find a step of the book in the recipes of its stage, the work of a read transaction.

    :param step_id: The step.
    :type step_id: StepId
    :param repos: Repositories of the transaction.
    :type repos: BookRepositories
    :returns: The step as the first recipe of its stage that holds it keeps it.
    :rtype: Step
    :raises NotFoundError: If the book has no such step, or no recipe of its stage holds it.
    """
    return step_of_stage(repos.recipes, repos.recipes.stage_of(step_id), step_id)
