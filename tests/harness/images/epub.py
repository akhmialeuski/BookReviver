"""EPUB files for the tests: a book of one navigation document, and the reading of that document back."""

import zipfile
from typing import TYPE_CHECKING, cast

from defusedxml.ElementTree import fromstring

if TYPE_CHECKING:
    from pathlib import Path
    from xml.etree.ElementTree import Element

MIMETYPE: str = 'application/epub+zip'
NAVIGATION_PATH: str = 'EPUB/nav.xhtml'
CONTAINER: str = (
    '<?xml version="1.0"?>\n'
    '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
    '<rootfiles><rootfile full-path="EPUB/content.opf" media-type="application/oebps-package+xml"/></rootfiles>'
    '</container>'
)
PACKAGE: str = (
    '<?xml version="1.0"?>\n'
    '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="id">'
    '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:identifier id="id">book</dc:identifier>'
    '<dc:title>Book</dc:title><dc:language>rus</dc:language></metadata>'
    '<manifest><item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/></manifest>'
    '<spine/></package>'
)


def write_epub(path: Path, *, navigation: str) -> Path:
    """Write an EPUB whose package holds one navigation document.

    :param path: Path of the file to write.
    :type path: Path
    :param navigation: The navigation document.
    :type navigation: str
    :returns: The path of the file.
    :rtype: Path
    """
    with zipfile.ZipFile(path, 'w') as book:
        book.writestr('mimetype', MIMETYPE, compress_type=zipfile.ZIP_STORED)
        book.writestr('META-INF/container.xml', CONTAINER)
        book.writestr('EPUB/content.opf', PACKAGE)
        book.writestr(NAVIGATION_PATH, navigation)
    return path


def read_navigation(path: Path) -> Element:
    """Read the navigation document of an EPUB ``write_epub`` wrote.

    :param path: Path of the EPUB.
    :type path: Path
    :returns: The root element of the document.
    :rtype: Element
    """
    with zipfile.ZipFile(path) as book:
        return cast('Element', fromstring(book.read(NAVIGATION_PATH)))
