"""The page list of an EPUB 3, which names the numbers printed on the pages of the paper book.

A reading system shows these numbers beside the text and jumps to a page by its number. The list is a ``nav`` element
of type ``page-list`` in the navigation document, an ordered list of links, one for each page that prints a number.
The pages of the book are fixed pages, one content document each, so a link names the content document of its page.

The navigation document is the item of the package whose properties say ``nav``, found from the package document the
container names. The file is written anew with the navigation document changed and every other entry as it was, the
``mimetype`` first and stored, as the Open Container Format requires. The files of the book may come from elsewhere, so
they are read with ``defusedxml``.
"""

import io
import zipfile
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, override
from xml.etree import ElementTree as ET

from anyio import to_thread
from defusedxml.ElementTree import fromstring

from bookreviver.domain.editions import PAGE_NAME
from bookreviver.ports.imaging import PageLabelWriter

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from bookreviver.domain.page_label_rules import BookLabeling, PrintedNumber

XHTML_NAMESPACE: str = 'http://www.w3.org/1999/xhtml'
EPUB_NAMESPACE: str = 'http://www.idpf.org/2007/ops'
PAGE_LIST_TYPE: str = 'page-list'
NAV_ELEMENT: str = 'nav'
HIDDEN_ATTRIBUTE: str = 'hidden'
# Name of the content document of a page, from its position in the book counted from 1
DEFAULT_HREF_TEMPLATE: str = f'{PAGE_NAME}.xhtml'
CONTAINER_FILE: str = 'META-INF/container.xml'
CONTAINER_NAMESPACE: str = 'urn:oasis:names:tc:opendocument:xmlns:container'
PACKAGE_NAMESPACE: str = 'http://www.idpf.org/2007/opf'
NAV_PROPERTY: str = 'nav'
MIMETYPE_FILE: str = 'mimetype'
REWRITTEN_SUFFIX: str = '.rewriting'
NO_NAVIGATION: str = '{name} names no navigation document.'

ET.register_namespace('', XHTML_NAMESPACE)
ET.register_namespace('epub', EPUB_NAMESPACE)


def _xhtml(name: str) -> str:
    """Qualify an element name with the namespace of XHTML.

    :param name: Local name of the element.
    :type name: str
    :returns: The name in the form ElementTree keeps.
    :rtype: str
    """
    return f'{{{XHTML_NAMESPACE}}}{name}'


class EpubPageList(PageLabelWriter):
    """Writes the printed numbers of a book as the page list of the navigation document of its EPUB."""

    def __init__(self, *, href_template: str = DEFAULT_HREF_TEMPLATE) -> None:
        """Link every number to the content document its page is in.

        :param href_template: Address of the content document of a page, relative to the navigation document, in which
                              ``{position}`` is the position of the page among the pages of the book, from 1.
        :type href_template: str
        """
        self._href_template = href_template

    @override
    async def write(self, target: Path, labeling: BookLabeling) -> None:
        """Replace the page list of the navigation document of an EPUB with the numbers the pages of the book print.

        The list is hidden, since a reading system builds its own page navigation from it, and it is left out when no
        page prints a number. The rest of the book stays as it is.

        :param target: The EPUB, whose navigation document is an XHTML file with a body.
        :type target: Path
        :param labeling: The numbering of the book, of which the printed numbers are written.
        :type labeling: BookLabeling
        :raises ValueError: If the book names no navigation document, or the document has no body.
        :raises ParseError: If the container, the package or the navigation document is not well-formed XML.
        """
        await to_thread.run_sync(self._rewrite, target, labeling.printed)

    def _rewrite(self, target: Path, printed: Sequence[PrintedNumber]) -> None:
        """Write the book anew with the page list in its navigation document, which blocks, so it runs in a thread.

        :param target: The EPUB.
        :type target: Path
        :param printed: The numbers the pages print, in the order of the pages.
        :type printed: Sequence[PrintedNumber]
        :raises ValueError: If the book names no navigation document, or the document has no body.
        """
        rewritten = target.with_name(target.name + REWRITTEN_SUFFIX)
        with zipfile.ZipFile(target) as book, zipfile.ZipFile(rewritten, 'w') as copy:
            navigation = self._navigation(book, target.name)
            entries = sorted(book.infolist(), key=lambda entry: entry.filename != MIMETYPE_FILE)
            for entry in entries:
                content = book.read(entry)
                if entry.filename == navigation:
                    content = self._listed(content, navigation, printed)
                copy.writestr(entry, content)
        rewritten.replace(target)

    @staticmethod
    def _navigation(book: zipfile.ZipFile, name: str) -> str:
        """Find the navigation document of a book from its container and its package document.

        :param book: The EPUB.
        :type book: zipfile.ZipFile
        :param name: Name of the file, which an error names.
        :type name: str
        :returns: Name of the entry of the navigation document.
        :rtype: str
        :raises ValueError: If the package names no navigation document.
        """
        container = fromstring(book.read(CONTAINER_FILE))
        rootfile = container.find(f'.//{{{CONTAINER_NAMESPACE}}}rootfile')
        package_path = '' if rootfile is None else rootfile.get('full-path', '')
        package = fromstring(book.read(package_path))
        for item in package.iter(f'{{{PACKAGE_NAMESPACE}}}item'):
            if NAV_PROPERTY in item.get('properties', '').split():
                return str(PurePosixPath(package_path).parent / item.get('href', ''))
        raise ValueError(NO_NAVIGATION.format(name=name))

    def _listed(self, document: bytes, name: str, printed: Sequence[PrintedNumber]) -> bytes:
        """Write the page list into a navigation document.

        :param document: The navigation document.
        :type document: bytes
        :param name: Name of the document, which an error names.
        :type name: str
        :param printed: The numbers the pages print, in the order of the pages.
        :type printed: Sequence[PrintedNumber]
        :returns: The document with the page list.
        :rtype: bytes
        :raises ValueError: If the document has no body.
        """
        root = fromstring(document)
        body = root.find(_xhtml('body'))
        if body is None:
            err_msg = f'{name} has no body to hold a page list.'
            raise ValueError(err_msg)

        for nav in body.findall(_xhtml(NAV_ELEMENT)):
            if PAGE_LIST_TYPE in nav.get(f'{{{EPUB_NAMESPACE}}}type', '').split():
                body.remove(nav)

        if printed:
            attributes = {f'{{{EPUB_NAMESPACE}}}type': PAGE_LIST_TYPE, HIDDEN_ATTRIBUTE: HIDDEN_ATTRIBUTE}
            nav = ET.SubElement(body, _xhtml(NAV_ELEMENT), attributes)
            items = ET.SubElement(nav, _xhtml('ol'))
            for number in printed:
                item = ET.SubElement(items, _xhtml('li'))
                link = ET.SubElement(item, _xhtml('a'), {'href': self._href_template.format(position=number.index + 1)})
                link.text = number.label

        written = io.BytesIO()
        ET.ElementTree(root).write(written, encoding='utf-8', xml_declaration=True)
        return written.getvalue()
