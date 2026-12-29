"""Imaging ports: grouping an upload into sources, reading one source, extracting scans and cutting tile pyramids.

Import runs these ports in order. The ``SourceInspector`` first splits the staged files of an upload into sources,
since which files make one source depends on the format, and then describes each source and its scans on its own,
so one unreadable file never stops the others. The ``PageRasterizer`` writes each scan of a source as a JPEG or a PNG at
its native resolution, in the format the caller chose from the scan's colour and the book's image policy, and the
``Tiler`` cuts that image into the tile pyramid and the thumbnail the viewer shows. All three read and write local
paths handed out by the storage ports.

The ports of the other direction write what the book became. The ``BookBinder`` binds the pages the Typesetting
stage set into one file of an output format, and the ``PageLabelWriter`` puts the numbering of a book, which the
pagination sections give, into that file, as the page labels of a PDF or the page list of an EPUB. The
``LayoutWriter`` writes the blocks of a page in one of the formats the readers of layouts share.
"""

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING

from attrs import frozen

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

    from bookreviver.domain.books import BookDetails
    from bookreviver.domain.images import ColorMode, Rendition, RenditionInfo
    from bookreviver.domain.page_label_rules import BookLabeling
    from bookreviver.domain.page_layout import PageLayout
    from bookreviver.domain.sources import SourceAnalysis, SourceKind, UploadedSource

# What every binder raises for a book of no page, as the contract of the port states
NO_PAGES: str = 'A book is bound from one page at least.'


class SourceInspector(ABC):
    """Groups the files of an upload into sources, and reads the scans, facts and metadata of one source."""

    @abstractmethod
    async def group(self, files: Mapping[str, Path]) -> Sequence[UploadedSource]:
        """Split the staged files of an upload into sources, any mix of kinds being accepted.

        Every file is a source of its own, except the index file and page files of an indirect DjVu document, which
        make one source together. The order of the upload is the order of the book, so nothing here sorts the files.

        :param files: Local paths of the staged files by their relative name in the upload, in the order the user gave
                      them. Two files can share a base name in different folders.
        :type files: Mapping[str, Path]
        :returns: The sources in the order of their main files in ``files``, which is the order their pages join the
                  book, whatever the names are. The names of a source are keys of ``files``.
        :rtype: Sequence[UploadedSource]
        :raises UploadRejectedError: If there are no files, or the type of a file is not accepted.
        """

    @abstractmethod
    async def inspect(self, kind: SourceKind, files: Sequence[Path]) -> SourceAnalysis:
        """Describe one source and its scans.

        :param kind: Kind of the source, as ``group`` found it.
        :type kind: SourceKind
        :param files: Local paths of the files of the source, in any order.
        :type files: Sequence[Path]
        :returns: Facts of every scan in the order of the source, the metadata of the format and suggested
                  description fields.
        :rtype: SourceAnalysis
        :raises UnsupportedSourceError: If the files are not a readable source of this kind.
        :raises ValueError: If the number of files does not fit the kind, such as two files for a PDF source.
        """


class PageRasterizer(ABC):
    """Produces the native-resolution image of one scan of a source."""

    @abstractmethod
    async def extract(
        self, kind: SourceKind, files: Sequence[Path], number: int, target: Path, *, full: Rendition
    ) -> None:
        """Write scan ``number`` of the source at ``target`` in the format ``full``, without re-encoding when possible.

        The caller chooses the format, because it knows the book's image policy, which no source knows. A JPEG
        that is already what the scan shows is copied byte for byte when ``full`` is a JPEG. A bilevel scan written as
        a PNG is a 1-bit PNG with exactly two values, and no format smooths its strokes.

        :param kind: Kind of the source, as ``group`` found it.
        :type kind: SourceKind
        :param files: Local paths of the files of the source, in any order.
        :type files: Sequence[Path]
        :param number: Number of the scan in its source, starting at 0.
        :type number: int
        :param target: Path to write the image at, whose name the caller has chosen to match ``full``.
        :type target: Path
        :param full: Format to write, ``Rendition.FULL_JPEG`` or ``Rendition.FULL_PNG``.
        :type full: Rendition
        :raises UnsupportedSourceError: If the files are not a readable source of this kind.
        :raises IndexError: If the source has no scan ``number``.
        :raises ValueError: If the number of files does not fit the kind, such as two files for a PDF source, or if
                            ``full`` is not a format of the ``full`` image.
        """


class Tiler(ABC):
    """Cuts a page image into a zoomable tile pyramid and a thumbnail."""

    @abstractmethod
    async def tile(self, image: Path, target_dir: Path) -> None:
        """Write an IIIF Image API level 0 pyramid of ``image`` into ``target_dir``.

        The ``id`` of its ``info.json`` names no address the pyramid is served from: the API sets it to the address the
        document is asked at, so a pyramid stays valid wherever its book is stored or served.

        :param image: Page image to cut.
        :type image: Path
        :param target_dir: Directory to create for the pyramid.
        :type target_dir: Path
        """

    @abstractmethod
    async def preview(self, image: Path, target: Path) -> None:
        """Write a JPEG of ``image`` for interactive previews at ``target``, never larger than the image.

        :param image: Page image to shrink.
        :type image: Path
        :param target: Path to write the preview at.
        :type target: Path
        """

    @abstractmethod
    async def thumbnail(self, image: Path, target: Path) -> None:
        """Write a small JPEG thumbnail of ``image`` at ``target``.

        :param image: Page image to shrink.
        :type image: Path
        :param target: Path to write the thumbnail at.
        :type target: Path
        """


class RenditionWriter(ABC):
    """Writes the files of a page version from the image a processor made: ``full``, ``preview`` and ``thumb``."""

    @abstractmethod
    async def write(self, image: Path, target_dir: Path, *, full: Rendition, color_mode: ColorMode) -> RenditionInfo:
        """Write ``full``, ``preview`` and ``thumb`` of ``image`` into the new directory ``target_dir``.

        ``full`` is the image in the format asked for: a bilevel image is a 1-bit PNG with exactly two values, a JPEG
        is written at the configured quality, and an image that already is a file of the format asked for is copied as
        it is. ``preview`` and ``thumb`` are always JPEG. The pyramid is cut apart by the ``Tiler``.

        :param image: Image the processor made, a PNG or a JPEG.
        :type image: Path
        :param target_dir: Directory to create, which holds the files.
        :type target_dir: Path
        :param full: Format of the ``full`` image, ``Rendition.FULL_JPEG`` or ``Rendition.FULL_PNG``.
        :type full: Rendition
        :param color_mode: Whether the image is bilevel, gray or colour.
        :type color_mode: ColorMode
        :returns: The size of the image and the format of its ``full`` file.
        :rtype: RenditionInfo
        :raises ValueError: If ``full`` is not a format of the ``full`` image.
        """


@frozen(kw_only=True)
class BoundPage:
    """The files of one page set anew in type, which a binder binds into a book.

    A leaf the program drew, such as a blank page put in for a missing one, was never set, so it is bound as an empty
    page of the paper of the setting it is given, which is the setting of a page beside it.

    :ivar setting: The setting of the page, as ``PageSetting.to_data`` writes it.
    :ivar image: The set page as an image, of the size of the page it was set from, or None for a blank leaf.
    :ivar document: The set page as a PDF of one page, or None for a blank leaf.
    """

    setting: Path
    image: Path | None = None
    document: Path | None = None


class BookBinder(ABC):
    """Binds the pages of a book set anew in type into one file of an output format."""

    @abstractmethod
    async def bind(self, pages: Sequence[BoundPage], details: BookDetails, identifier: str, target: Path) -> None:
        """Write the book with one page for each page given, in their order, and its description.

        :param pages: The pages of the book in book order.
        :type pages: Sequence[BoundPage]
        :param details: The description of the book, of which the file keeps its title, authors and languages.
        :type details: BookDetails
        :param identifier: A name of the book that every edition of it carries, by which a reader knows a new edition
                           of a book it holds.
        :type identifier: str
        :param target: Path of the file to write, which does not exist yet.
        :type target: Path
        :raises ValueError: If no page is given.
        """


class PageLabelWriter(ABC):
    """Writes the numbering of a book into a file of one output format, which keeps what it can of it."""

    @abstractmethod
    async def write(self, target: Path, labeling: BookLabeling) -> None:
        """Replace the numbering the file keeps with the numbering of the book.

        A PDF keeps the page label rules, and an EPUB the numbers the pages print, so each format writes its own part
        of ``labeling`` and ignores the other. Writing again replaces what an earlier write left.

        :param target: The file to change in place, whose pages are the pages of the book, in the same order.
        :type target: Path
        :param labeling: The numbering of the pages of the book that are in the output.
        :type labeling: BookLabeling
        :raises ValueError: If the numbering names a page the file does not have.
        """


class LayoutWriter(ABC):
    """Writes the layout of one page in one export format."""

    @abstractmethod
    async def write(self, layout: PageLayout) -> bytes:
        """Write the blocks of the page with their kinds and their reading order.

        :param layout: The blocks of the page on the image they were found on.
        :type layout: PageLayout
        :returns: The document of the format.
        :rtype: bytes
        """
