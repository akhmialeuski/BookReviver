"""Provider of the imaging adapters: the source reader, the tiler, the writers of renditions and layouts, the binders.

The adapters keep no per-request state, so one instance of each serves the whole application. One ``SourceReader``
serves as both the source inspector and the page rasterizer, and this provider is where its formats are registered:
supporting another kind of source adds its format to the list in ``source_reader``. The formats and the tiler read
their sizes and quality from ``Settings.imaging``. The binder of the EPUB embeds the typefaces the Typesetting stage
sets pages in, which the plugin of the stage keeps with their licences.
"""

import logging
from collections.abc import Mapping

from dishka import AnyOf, Provider, Scope, provide

from bookreviver.adapters.imaging import (
    DjvuFormat,
    DjvuLibreTools,
    EpubBinder,
    EpubPageList,
    ImageFormat,
    PageXmlWriter,
    PdfBinder,
    PdfFormat,
    PdfLabelWriter,
    SourceReader,
    VipsRenditionWriter,
    VipsTiler,
)
from bookreviver.app.settings import Settings
from bookreviver.domain.editions import EditionFormat
from bookreviver.domain.page_layout import LayoutFormat
from bookreviver.plugins.typesetting.faces import FONTS_DIR
from bookreviver.ports.imaging import (
    BookBinder,
    LayoutWriter,
    PageLabelWriter,
    PageRasterizer,
    RenditionWriter,
    SourceInspector,
    Tiler,
)

logger = logging.getLogger(__name__)


class ImagingProvider(Provider):
    """Builds the imaging adapters, one of each per application, configured by the imaging settings."""

    scope = Scope.APP

    @provide(provides=AnyOf[SourceInspector, PageRasterizer])
    def source_reader(self, settings: Settings) -> SourceReader:
        """Build the reader with one format per kind of source, encoding scans at the configured JPEG quality.

        :param settings: Application settings, of which ``imaging.jpeg_quality`` is read.
        :type settings: Settings
        :returns: The reader dispatching to the PDF, image and DjVu formats.
        :rtype: SourceReader
        """
        jpeg_quality = settings.imaging.jpeg_quality
        djvu_tools = DjvuLibreTools.locate()
        if djvu_tools is None:
            logger.warning(
                'The DjVuLibre tools djvused, djvudump and ddjvu are not installed, so every DjVu source will be '
                'refused. Install the djvulibre package to read DjVu.'
            )
        djvu = DjvuFormat(tools=djvu_tools, jpeg_quality=jpeg_quality, timeout_s=settings.imaging.djvulibre_timeout_s)
        return SourceReader(
            formats=(PdfFormat(jpeg_quality=jpeg_quality), ImageFormat(jpeg_quality=jpeg_quality), djvu)
        )

    @provide
    def rendition_writer(self, settings: Settings) -> RenditionWriter:
        """Build the writer of the files of a page version with the configured preview and thumbnail sizes.

        :param settings: Application settings, of which the ``imaging`` group is read.
        :type settings: Settings
        :returns: The libvips rendition writer.
        :rtype: RenditionWriter
        """
        imaging = settings.imaging
        return VipsRenditionWriter(
            preview_long_side_px=imaging.preview_long_side_px,
            thumbnail_long_side_px=imaging.thumbnail_long_side_px,
            jpeg_quality=imaging.jpeg_quality,
        )

    @provide
    def tiler(self, settings: Settings) -> Tiler:
        """Build the tiler with the configured tile, preview and thumbnail sizes and JPEG quality.

        :param settings: Application settings, of which the ``imaging`` group is read.
        :type settings: Settings
        :returns: The libvips tiler.
        :rtype: Tiler
        """
        imaging = settings.imaging
        return VipsTiler(
            tile_size_px=imaging.tile_size_px,
            preview_long_side_px=imaging.preview_long_side_px,
            thumbnail_long_side_px=imaging.thumbnail_long_side_px,
            jpeg_quality=imaging.jpeg_quality,
        )

    @provide
    def layout_writers(self) -> Mapping[LayoutFormat, LayoutWriter]:
        """Build the writer of the layout of a page for each format it is exported in.

        :returns: The writer of each format.
        :rtype: Mapping[LayoutFormat, LayoutWriter]
        """
        return {LayoutFormat.PAGE_XML: PageXmlWriter()}

    @provide
    def book_binders(self) -> Mapping[EditionFormat, BookBinder]:
        """Build the binder of the book for each format it is bound in.

        :returns: The binder of each format.
        :rtype: Mapping[EditionFormat, BookBinder]
        """
        return {EditionFormat.PDF: PdfBinder(), EditionFormat.EPUB: EpubBinder(fonts=FONTS_DIR)}

    @provide
    def page_label_writers(self) -> Mapping[EditionFormat, PageLabelWriter]:
        """Build the writer of the numbering of the book for each format it is bound in.

        :returns: The writer of each format.
        :rtype: Mapping[EditionFormat, PageLabelWriter]
        """
        return {EditionFormat.PDF: PdfLabelWriter(), EditionFormat.EPUB: EpubPageList()}
