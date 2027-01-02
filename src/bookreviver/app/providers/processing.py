"""Provider of the processing feature: the catalogue of processors and the services that run recipes and keep edits.

The catalogue and the executor of processors keep no per-request state, so one of each serves the whole application.
The catalogue loads the plugins of the pools the settings name when it is built, from the same source that each process
of the executor builds its own catalogue from. The executor starts its processes when the container first builds it,
which the lifespan does at start-up, and stops them when the container closes. The recipes, the writer of the stage
records and the starter of jobs keep no state either, so one of each serves the application too, and each service
declares the ones it uses. Everything that serves a request or a job is built for it, and works on the book it is
given: the service of the requests and the services of the manual edits, of the settings of pages, of carrying them
over, of what a run takes away and of the resets of steps. The runner of the steps and the work of the jobs that run
them have a provider of their own, ``RunsProvider``. The IIIF root comes from the mount point of the IIIF routes, which
only ``api`` knows, as it does for the import.
"""

from collections.abc import AsyncIterator, Mapping
from contextlib import AsyncExitStack
from datetime import timedelta

from dishka import Provider, Scope, provide

from bookreviver.adapters.execution.process_pool import ProcessPoolStepExecutor
from bookreviver.app.plugins import EntryPointCatalogSource
from bookreviver.app.recipe_defaults import load_default_recipes
from bookreviver.app.settings import Settings
from bookreviver.core.plugins import ProcessorCatalog
from bookreviver.domain.editions import EditionFormat
from bookreviver.ports.imaging import BookBinder, PageLabelWriter
from bookreviver.ports.processing import StepExecutor
from bookreviver.services.editions import Editions
from bookreviver.services.edits import EditService
from bookreviver.services.job_starter import JobStarter, ProcessingConfig
from bookreviver.services.model_installs import ModelInstalls
from bookreviver.services.page_carry import CarryOverService
from bookreviver.services.page_history import PageHistoryService
from bookreviver.services.page_settings import PageSettingsService
from bookreviver.services.processing import ProcessingService
from bookreviver.services.provider_keys import ProviderKeysService
from bookreviver.services.recipe_order import RecipeOrder
from bookreviver.services.recipe_profiles import RecipeProfiles
from bookreviver.services.recipes import DefaultRecipes, RecipeBook
from bookreviver.services.result_marks import ResultMarksService
from bookreviver.services.run_plans import RunImpactService
from bookreviver.services.stage_order import StageOrdering
from bookreviver.services.stage_records import StageRecords


class ProcessingProvider(Provider):
    """Builds the processing adapters once per application, and the processing services per request or job."""

    @provide(scope=Scope.APP)
    def catalog_source(self, settings: Settings) -> EntryPointCatalogSource:
        """Name the processors to load, in a value that each process of the steps builds the same catalogue from.

        :param settings: Application settings, of which the pools and what the processors read are used.
        :type settings: Settings
        :returns: The source of the catalogue.
        :rtype: EntryPointCatalogSource
        """
        return EntryPointCatalogSource(
            pools=settings.processing.worker_pools,
            settings=settings.processing.processor_settings(),
        )

    @provide(scope=Scope.APP)
    def processor_catalog(self, source: EntryPointCatalogSource) -> ProcessorCatalog:
        """Load the processors of the pools this process serves from the entry points.

        :param source: The source every catalogue of the application is built from.
        :type source: EntryPointCatalogSource
        :returns: The catalogue of processors.
        :rtype: ProcessorCatalog
        """
        return source()

    @provide(scope=Scope.APP)
    async def step_executor(self, source: EntryPointCatalogSource, settings: Settings) -> AsyncIterator[StepExecutor]:
        """Start the pool of processes that runs the steps of processors, and stop it with the application.

        :param source: The source each pool process builds its own catalogue from.
        :type source: EntryPointCatalogSource
        :param settings: Application settings, of which ``processing.step_processes`` and
                         ``processing.preview_step_processes`` are read.
        :type settings: Settings
        :returns: Iterator yielding the started executor, whose previews have processes of their own and whose full
                  runs have the rest, and stopping its processes afterwards.
        :rtype: AsyncIterator[StepExecutor]
        """
        previews = settings.processing.preview_step_processes
        # An exit stack rather than `async with` around the yield: dishka drives this generator (ASYNC119)
        stack = AsyncExitStack()
        try:
            yield await stack.enter_async_context(
                ProcessPoolStepExecutor(
                    source=source, run_slots=settings.processing.step_processes - previews, preview_slots=previews
                )
            )
        finally:
            await stack.aclose()

    @provide(scope=Scope.APP)
    def recipe_order(self, processors: ProcessorCatalog) -> RecipeOrder:
        """Read the order the processors ask for from their specs.

        :param processors: The processors the application can run.
        :type processors: ProcessorCatalog
        :returns: The finder of steps that stand off their place.
        :rtype: RecipeOrder
        """
        return RecipeOrder(processors)

    @provide(scope=Scope.APP)
    def stage_ordering(self, processors: ProcessorCatalog, recipes: RecipeBook) -> StageOrdering:
        """Read the stages the processors read from their specs.

        :param processors: The processors the application can run.
        :type processors: ProcessorCatalog
        :param recipes: The recipes of the books, which store the recipes a stage starts with.
        :type recipes: RecipeBook
        :returns: The reader and setter of the order of the stages of books.
        :rtype: StageOrdering
        """
        return StageOrdering(processors=processors, recipes=recipes)

    @provide(scope=Scope.APP)
    def default_recipes(self, settings: Settings) -> DefaultRecipes:
        """Read the recipes a stage starts with from the file the settings name, once.

        :param settings: Application settings, of which ``processing.recipes_file`` is read.
        :type settings: Settings
        :returns: The default recipes.
        :rtype: DefaultRecipes
        """
        return load_default_recipes(settings.processing.recipes_file)

    @provide(scope=Scope.APP)
    def processing_config(self, settings: Settings) -> ProcessingConfig:
        """Read the retention period and the size of a preview from the settings.

        :param settings: Application settings, of which the ``processing`` and ``imaging`` groups are read.
        :type settings: Settings
        :returns: The bounds of processing.
        :rtype: ProcessingConfig
        """
        return ProcessingConfig(
            preview_retention=timedelta(hours=settings.processing.preview_retention_hours),
            preview_long_side_px=settings.imaging.preview_long_side_px,
            # A run takes every process the executor keeps for full runs, which is all but those of the previews
            parallel_pages=settings.processing.step_processes - settings.processing.preview_step_processes,
        )

    @provide(scope=Scope.APP)
    def recipe_book(self, processors: ProcessorCatalog, defaults: DefaultRecipes, order: RecipeOrder) -> RecipeBook:
        """Build the recipes of the books, which keep no state and work on the book they are given.

        :param processors: The processors the application can run.
        :type processors: ProcessorCatalog
        :param defaults: The recipes a stage starts with.
        :type defaults: DefaultRecipes
        :param order: The finder of steps that stand off their place.
        :type order: RecipeOrder
        :returns: The recipes.
        :rtype: RecipeBook
        """
        return RecipeBook(processors=processors, defaults=defaults, order=order)

    @provide(scope=Scope.APP)
    def stage_records(self) -> StageRecords:
        """Build the writer of the stage records, which keeps no state and writes through the transaction it is given.

        :returns: The writer of the stage records.
        :rtype: StageRecords
        """
        return StageRecords()

    @provide(scope=Scope.APP)
    def job_starter(self, config: ProcessingConfig) -> JobStarter:
        """Build the putter of new jobs, which keeps no state and puts them on the queue of the book it is given.

        :param config: The retention period of a preview.
        :type config: ProcessingConfig
        :returns: The job starter.
        :rtype: JobStarter
        """
        return JobStarter(config=config)

    @provide(scope=Scope.APP)
    def editions(
        self,
        binders: Mapping[EditionFormat, BookBinder],
        label_writers: Mapping[EditionFormat, PageLabelWriter],
        starter: JobStarter,
    ) -> Editions:
        """Build the binding of the editions of books, which works on the book it is given.

        :param binders: The binder of each format.
        :type binders: Mapping[EditionFormat, BookBinder]
        :param label_writers: The writer of the numbering of the book of each format.
        :type label_writers: Mapping[EditionFormat, PageLabelWriter]
        :param starter: Putter of new jobs.
        :type starter: JobStarter
        :returns: The binding of editions.
        :rtype: Editions
        """
        return Editions(binders=binders, label_writers=label_writers, starter=starter)

    @provide(scope=Scope.REQUEST)
    def model_installs(
        self, processors: ProcessorCatalog, starter: JobStarter, keys: ProviderKeysService
    ) -> ModelInstalls:
        """Build the lister and installer of the models a step chooses, for the account of a request.

        :param processors: The processors the application can run.
        :type processors: ProcessorCatalog
        :param starter: Putter of new jobs.
        :type starter: JobStarter
        :param keys: The keys of the cloud providers, which tell which providers have ready models.
        :type keys: ProviderKeysService
        :returns: The models of the steps.
        :rtype: ModelInstalls
        """
        return ModelInstalls(processors=processors, starter=starter, keys=keys)

    @provide(scope=Scope.REQUEST)
    def processing_service(
        self,
        processors: ProcessorCatalog,
        recipes: RecipeBook,
        records: StageRecords,
        starter: JobStarter,
        models: ModelInstalls,
    ) -> ProcessingService:
        """Build the processing service of a request.

        :param processors: The processors the application can run.
        :type processors: ProcessorCatalog
        :param recipes: The recipes of the books.
        :type recipes: RecipeBook
        :param records: Writer of the stage records.
        :type records: StageRecords
        :param starter: Putter of new jobs.
        :type starter: JobStarter
        :param models: Installer of the models a step chooses.
        :type models: ModelInstalls
        :returns: The processing service.
        :rtype: ProcessingService
        """
        return ProcessingService(
            processors=processors, recipes=recipes, records=records, starter=starter, models=models
        )

    @provide(scope=Scope.REQUEST)
    def recipe_profiles(self, recipes: RecipeBook, processing: ProcessingService) -> RecipeProfiles:
        """Build the service of the recipe profiles of a request.

        :param recipes: The recipes of the books.
        :type recipes: RecipeBook
        :param processing: The processing service of the request, which puts the steps of a profile into a recipe.
        :type processing: ProcessingService
        :returns: The profiles service.
        :rtype: RecipeProfiles
        """
        return RecipeProfiles(recipes=recipes, processing=processing)

    @provide(scope=Scope.REQUEST)
    def edit_service(self, processors: ProcessorCatalog) -> EditService:
        """Build the edit service of a request.

        :param processors: The processors the application can run.
        :type processors: ProcessorCatalog
        :returns: The edit service.
        :rtype: EditService
        """
        return EditService(processors=processors)

    @provide(scope=Scope.REQUEST)
    def page_settings_service(self, processors: ProcessorCatalog) -> PageSettingsService:
        """Build the page settings service of a request.

        :param processors: The processors the application can run.
        :type processors: ProcessorCatalog
        :returns: The page settings service.
        :rtype: PageSettingsService
        """
        return PageSettingsService(processors=processors)

    @provide(scope=Scope.REQUEST)
    def run_impact_service(self, recipes: RecipeBook) -> RunImpactService:
        """Build the run impact service of a request.

        :param recipes: The recipes of the books.
        :type recipes: RecipeBook
        :returns: The run impact service.
        :rtype: RunImpactService
        """
        return RunImpactService(recipes=recipes)

    @provide(scope=Scope.REQUEST)
    def carry_over_service(self) -> CarryOverService:
        """Build the carry-over service of a request.

        :returns: The carry-over service.
        :rtype: CarryOverService
        """
        return CarryOverService()

    @provide(scope=Scope.REQUEST)
    def page_history_service(
        self, recipes: RecipeBook, records: StageRecords, starter: JobStarter
    ) -> PageHistoryService:
        """Build the page history service of a request.

        :param recipes: The recipes of the books, which the undo of a replacement of the type of a step asks.
        :type recipes: RecipeBook
        :param records: Writer of the stage records.
        :type records: StageRecords
        :param starter: Putter of new jobs, which queues the clear of a step.
        :type starter: JobStarter
        :returns: The page history service.
        :rtype: PageHistoryService
        """
        return PageHistoryService(recipes=recipes, records=records, starter=starter)

    @provide(scope=Scope.REQUEST)
    def result_marks_service(self) -> ResultMarksService:
        """Build the result marks service of a request.

        :returns: The result marks service.
        :rtype: ResultMarksService
        """
        return ResultMarksService()
