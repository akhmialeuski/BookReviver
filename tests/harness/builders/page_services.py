"""Building the page service of a test over a catalogue database of the test's database and the local asset store."""

from typing import TYPE_CHECKING

from bookreviver.adapters.ordering.fractional import FractionalOrderKeys
from bookreviver.core.plugins import ProcessorCatalog
from bookreviver.plugins.pages.blank import BlankPage
from bookreviver.plugins.split.split_none import SplitNone
from bookreviver.ports.runtime import BookEvents, BookJobs
from bookreviver.services.base_versions import BaseVersions
from bookreviver.services.book_steps import BookSteps
from bookreviver.services.pages import PageService
from bookreviver.services.pages_work import PageKeeping
from bookreviver.services.stage_records import StageRecords
from bookreviver.services.steps import StepRunner
from tests.harness.adapters.imaging import vips_renditions, vips_tiler
from tests.harness.fakes.in_process_executor import InProcessStepExecutor
from tests.harness.fakes.processors import BookSizedProcessor

if TYPE_CHECKING:
    from bookreviver.ports.imaging import RenditionWriter, Tiler
    from bookreviver.ports.ordering import OrderKeys
    from tests.harness.adapters.manual_board import ManualJobBoard
    from tests.harness.adapters.recording_events import RecordingEventBus


def make_base_versions(tiler: Tiler | None = None) -> BaseVersions:
    """Build the builder of base versions over the real processors of a whole scan and of a blank leaf.

    :param tiler: Tiler that cuts the files of a scan, such as a mock of the port in a unit test, or None for the
                  libvips tiler.
    :type tiler: Tiler | None
    :returns: The builder, whose catalogue names the two processors by their roles.
    :rtype: BaseVersions
    """
    return BaseVersions(
        tiler=vips_tiler() if tiler is None else tiler, processors=ProcessorCatalog([SplitNone(), BlankPage()])
    )


def make_page_service(
    runtime: tuple[RecordingEventBus, ManualJobBoard],
    *,
    order_keys: OrderKeys | None = None,
    renditions: RenditionWriter | None = None,
) -> PageService:
    """Build a page service, as the application builds its one.

    :param runtime: The event bus and the job board the books of the service open their channel and their queues on,
                    which are registered as the parts of a book.
    :type runtime: tuple[RecordingEventBus, ManualJobBoard]
    :param order_keys: Order keys to build keys with, or None for the fractional-indexing adapter.
    :type order_keys: OrderKeys | None
    :param renditions: Writer of the files of a version, or None for the libvips writer.
    :type renditions: RenditionWriter | None
    :returns: The service, whose processors are the real ``split.none`` and ``pages.blank``, and whose tiler and writer of
              renditions are the libvips ones the application builds.
    :rtype: PageService
    """
    events, board = runtime
    BookEvents.register(events.open)
    BookJobs.register(board.open)

    tiler = vips_tiler()
    catalogue = ProcessorCatalog([SplitNone(), BlankPage(), BookSizedProcessor()])

    return PageService(
        keeping=PageKeeping(
            order_keys=order_keys or FractionalOrderKeys(),
            base_versions=BaseVersions(tiler=tiler, processors=catalogue),
            runner=StepRunner(
                executor=InProcessStepExecutor(catalogue),
                renditions=vips_renditions() if renditions is None else renditions,
                tiler=tiler,
            ),
            book_steps=BookSteps(catalogue),
            records=StageRecords(),
        ),
    )
