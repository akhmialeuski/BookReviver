"""Provider of the runs of steps: the runner of processors, the engine and the opener of runs, and the work of the jobs.

The runner, the engine that runs the steps of a job, what opens the work of a run, the detector of the content of pages
and the measure of a book keep no state of a job, so one of each serves the whole application. The work of the
processing jobs and what queues the jobs that follow from a run are built for each job, and work on the book given.
"""

from dishka import Provider, Scope, provide

from bookreviver.core.plugins import ProcessorCatalog
from bookreviver.ports.imaging import RenditionWriter, Tiler
from bookreviver.ports.ordering import OrderKeys
from bookreviver.ports.processing import StepExecutor
from bookreviver.ports.tracing import Tracer
from bookreviver.services.book_measure import BookMeasure
from bookreviver.services.content_detection import ContentDetector
from bookreviver.services.job_starter import JobStarter, ProcessingConfig
from bookreviver.services.pages import PageService
from bookreviver.services.processing_jobs import ProcessingJobs
from bookreviver.services.provider_keys import ProviderKeysService
from bookreviver.services.recipes import RecipeBook
from bookreviver.services.run_follow_ups import RunFollowUps
from bookreviver.services.stage_records import StageRecords
from bookreviver.services.stage_runs import StageRuns
from bookreviver.services.stage_work import StageEngine
from bookreviver.services.steps import StepRunner


class RunsProvider(Provider):
    """Builds the runner and the engine of the runs once per application, and the work of the jobs per job."""

    @provide(scope=Scope.APP)
    def step_runner(self, executor: StepExecutor, renditions: RenditionWriter, tiler: Tiler) -> StepRunner:
        """Build the runner of processors over the imaging ports.

        :param executor: Executor that runs the steps of the processors.
        :type executor: StepExecutor
        :param renditions: Writer of the files of a page version.
        :type renditions: RenditionWriter
        :param tiler: Tiler of the application.
        :type tiler: Tiler
        :returns: The runner.
        :rtype: StepRunner
        """
        return StepRunner(executor=executor, renditions=renditions, tiler=tiler)

    @provide(scope=Scope.APP)
    def stage_engine(
        self, runner: StepRunner, processors: ProcessorCatalog, tracer: Tracer, config: ProcessingConfig
    ) -> StageEngine:
        """Build what runs the steps of every job, which keeps no state of a job.

        :param runner: Runner of processors.
        :type runner: StepRunner
        :param processors: The processors the application can run.
        :type processors: ProcessorCatalog
        :param tracer: Tracer of the application.
        :type tracer: Tracer
        :param config: The size of a preview and the pages a run processes together.
        :type config: ProcessingConfig
        :returns: The engine of the runs.
        :rtype: StageEngine
        """
        return StageEngine(runner=runner, processors=processors, tracer=tracer, config=config)

    @provide(scope=Scope.APP)
    def stage_runs(
        self, engine: StageEngine, recipes: RecipeBook, records: StageRecords, order_keys: OrderKeys
    ) -> StageRuns:
        """Build what opens the work of the runs and the previews of a job, which keeps no state of a job.

        :param engine: What runs the steps.
        :type engine: StageEngine
        :param recipes: The recipes of the books.
        :type recipes: RecipeBook
        :param records: Writer of the stage records.
        :type records: StageRecords
        :param order_keys: Order keys of the application.
        :type order_keys: OrderKeys
        :returns: The opener of the work of the runs.
        :rtype: StageRuns
        """
        return StageRuns(engine=engine, recipes=recipes, records=records, order_keys=order_keys)

    @provide(scope=Scope.APP)
    def content_detector(self, runner: StepRunner, processors: ProcessorCatalog) -> ContentDetector:
        """Build the detection of the content of the pages, which keeps no state of a job.

        :param runner: Runner of processors.
        :type runner: StepRunner
        :param processors: The processors the application can run.
        :type processors: ProcessorCatalog
        :returns: The detector.
        :rtype: ContentDetector
        """
        return ContentDetector(runner=runner, processors=processors)

    @provide(scope=Scope.APP)
    def book_measure(self, recipes: RecipeBook) -> BookMeasure:
        """Build the measure of a book, which keeps no state of a job.

        :param recipes: The recipes of the books, into which the measure is written.
        :type recipes: RecipeBook
        :returns: The measure.
        :rtype: BookMeasure
        """
        return BookMeasure(recipes=recipes)

    @provide(scope=Scope.REQUEST)
    def run_follow_ups(self, starter: JobStarter, pages: PageService) -> RunFollowUps:
        """Build what queues the jobs that follow from a run that ended well.

        :param starter: Putter of new jobs, which queues the collection and the run of the leaves after a run.
        :type starter: JobStarter
        :param pages: The page service of the job, which queues the detection of the content of the pages a split made.
        :type pages: PageService
        :returns: The follow-ups of the runs.
        :rtype: RunFollowUps
        """
        return RunFollowUps(starter=starter, pages=pages)

    @provide(scope=Scope.REQUEST)
    def processing_jobs(
        self,
        runs: StageRuns,
        detector: ContentDetector,
        measure: BookMeasure,
        follow_ups: RunFollowUps,
        keys: ProviderKeysService,
    ) -> ProcessingJobs:
        """Build the work of the processing jobs.

        :param runs: What opens the work of the runs and the previews.
        :type runs: StageRuns
        :param detector: The detection of the content of the pages.
        :type detector: ContentDetector
        :param measure: The measure of a book.
        :type measure: BookMeasure
        :param follow_ups: What queues the jobs that follow from a run.
        :type follow_ups: RunFollowUps
        :param keys: The keys of the cloud providers, of which a run and a preview read those of the owner of the job.
        :type keys: ProviderKeysService
        :returns: The jobs.
        :rtype: ProcessingJobs
        """
        return ProcessingJobs(runs=runs, detector=detector, measure=measure, follow_ups=follow_ups, keys=keys)
