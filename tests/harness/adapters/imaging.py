"""The imaging adapters of the application, built by its provider from default settings for the tests of images.

A test that watches the writer, or needs it to do something else at one moment, patches its ``write`` with an
autospec spy that calls the real method.
"""

from contextlib import ExitStack, contextmanager
from typing import TYPE_CHECKING, cast
from unittest.mock import patch
from uuid import UUID

from bookreviver.app.providers.imaging import ImagingProvider
from bookreviver.app.settings import ImagingSettings, Settings
from bookreviver.domain.ids import PageId
from bookreviver.domain.keys import KeySegment

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Iterator
    from pathlib import Path
    from unittest.mock import Mock

    from bookreviver.adapters.imaging import SourceReader
    from bookreviver.adapters.imaging.renditions import VipsRenditionWriter
    from bookreviver.adapters.imaging.tiler import VipsTiler
    from bookreviver.domain.images import ColorMode, Rendition, RenditionInfo

FULL_DISK: str = 'No space left on device'
# Settings whose imaging group holds its defaults, the one group the imaging provider reads
SETTINGS: Settings = Settings.model_construct(imaging=ImagingSettings())


def source_reader() -> SourceReader:
    """Build the reader of the sources with the provider of the application, from default settings.

    :returns: The reader, with every format the application registers.
    :rtype: SourceReader
    """
    return cast('SourceReader', ImagingProvider().source_reader(SETTINGS))


def vips_tiler() -> VipsTiler:
    """Build the libvips tiler with the provider of the application, from default settings.

    :returns: The tiler, with the default tile, preview and thumbnail sizes and JPEG quality.
    :rtype: VipsTiler
    """
    return cast('VipsTiler', ImagingProvider().tiler(SETTINGS))


def vips_renditions() -> VipsRenditionWriter:
    """Build the libvips writer of the files of a version with the provider of the application, from default settings.

    :returns: The writer, with the default preview and thumbnail sizes and JPEG quality.
    :rtype: VipsRenditionWriter
    """
    return cast('VipsRenditionWriter', ImagingProvider().rendition_writer(SETTINGS))


@contextmanager
def watched_writes(writer: VipsRenditionWriter) -> Iterator[Mock]:
    """Record every ``write`` of a writer while it writes the files as it always does.

    :param writer: The writer to watch.
    :type writer: VipsRenditionWriter
    :returns: A context whose value is the spy of ``write``, with the arguments of every call.
    :rtype: Iterator[Mock]
    """
    with patch.object(writer, 'write', autospec=True, side_effect=writer.write) as spy:
        yield spy


class WriterSpies:
    """Builds libvips writers that do something else before a write, each patched until the test ends.

    A test that needs the writer to fail, or to let another request act, gets one here, so the files written stay those
    of libvips.
    """

    def __init__(self, patches: ExitStack) -> None:
        """Keep the patches of the writers open until the stack is closed.

        :param patches: The stack the patch of every writer is entered on.
        :type patches: ExitStack
        """
        self._patches = patches

    def acting_on_first(
        self, act: Callable[[PageId], Awaitable[None]], *, writer: VipsRenditionWriter | None = None
    ) -> VipsRenditionWriter:
        """Make a writer let something else happen before it writes the first version, as a request would.

        The job holds no block while it writes files, so what ``act`` commits is what the job's own block finds after.

        :param act: Coroutine function called with the identifier of the page whose version is written first.
        :type act: Callable[[PageId], Awaitable[None]]
        :param writer: The writer a kit already holds, which is watched in place, or None for a new libvips writer.
        :type writer: VipsRenditionWriter | None
        :returns: The writer.
        :rtype: VipsRenditionWriter
        """
        return self._spied(vips_renditions() if writer is None else writer, act=act)

    def failing_first(self, count: int) -> VipsRenditionWriter:
        """Build a writer whose first writes fail, as a full disk would make them.

        :param count: Number of calls to fail before the writer writes.
        :type count: int
        :returns: The writer.
        :rtype: VipsRenditionWriter
        """
        return self._spied(vips_renditions(), failures=count)

    def _spied(
        self,
        writer: VipsRenditionWriter,
        *,
        act: Callable[[PageId], Awaitable[None]] | None = None,
        failures: int = 0,
    ) -> VipsRenditionWriter:
        """Make the first writes of a libvips writer fail, and its first write that does not let ``act`` run first.

        :param writer: The writer whose ``write`` is patched until the test ends.
        :type writer: VipsRenditionWriter
        :param act: Coroutine function called with the identifier of the page of the first write, or None.
        :type act: Callable[[PageId], Awaitable[None]] | None
        :param failures: Number of writes to fail.
        :type failures: int
        :returns: The writer.
        :rtype: VipsRenditionWriter
        """
        original = writer.write

        async def write(image: Path, target_dir: Path, *, full: Rendition, color_mode: ColorMode) -> RenditionInfo:
            """Fail, or let ``act`` run, then write the files with libvips.

            :param image: Image to write.
            :type image: Path
            :param target_dir: Directory to create, which lies under the directory of the page the version belongs to.
            :type target_dir: Path
            :param full: Format of the ``full`` image.
            :type full: Rendition
            :param color_mode: Colour of the image.
            :type color_mode: ColorMode
            :returns: What the libvips writer returns.
            :rtype: RenditionInfo
            :raises OSError: For the first ``failures`` writes.
            """
            if spy.await_count <= failures:
                raise OSError(FULL_DISK)
            if act is not None and spy.await_count == failures + 1:
                await act(PageId(UUID(target_dir.parts[target_dir.parts.index(KeySegment.PAGES) + 1])))
            return await original(image, target_dir, full=full, color_mode=color_mode)

        spy = self._patches.enter_context(patch.object(writer, 'write', autospec=True, side_effect=write))
        return writer
