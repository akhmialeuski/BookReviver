"""The book bound as one DjVu file from the pages the Typesetting stage set, through its PDF and ``pdf2djvu``.

``pdf2djvu`` turns a PDF into a bundled DjVu document page for page: it renders each page at a resolution it is given
and separates the type, which it encodes as a JB2 mask, from the pictures, which it encodes as IW44 layers, and it
writes the text of each page as its hidden text, so a reader can search and copy it. The book is bound as a PDF first,
as ``PdfBinder`` binds it, in a temporary directory, and converted at the resolution of the pages it was set from, the
highest of them, so the type is drawn as finely as the scans were read. The document gets the title, the authors, the
subject and the first language of the book as its metadata, which ``djvused`` writes in place of what ``pdf2djvu``
copied from the PDF, since a PDF names no language there.

A DjVu document keeps the numbering of a book as the titles of its pages, which a viewer shows and goes to.
``DjvuPageTitles`` writes the label the page label rules give each page, and gives a page no rule names the name of
its component, which is the title a page has when none is set. Both tools are run as ``djvu.py`` runs DjVuLibre: one
``subprocess.run`` with a list of arguments, no shell, a timeout and the exit status checked, in a worker thread.
A tool that fails or hangs fails the job of the binding, which the log of the server records.
"""

import enum
import json
import re
import shutil
import subprocess
import tempfile
from math import ceil
from pathlib import Path
from typing import TYPE_CHECKING, Self, override

from anyio import to_thread
from attrs import frozen

from bookreviver.adapters.imaging.pdf_binder import NO_PAGES, PdfBinder
from bookreviver.domain.books import ContributorRole
from bookreviver.domain.languages import language_tag
from bookreviver.domain.page_label_rules import rule_labels
from bookreviver.domain.typesetting import PageSetting
from bookreviver.ports.imaging import BookBinder, PageLabelWriter

if TYPE_CHECKING:
    from collections.abc import Sequence

    from bookreviver.domain.books import BookDetails
    from bookreviver.domain.page_label_rules import BookLabeling
    from bookreviver.ports.imaging import BoundPage

PDF_NAME: str = 'book.pdf'
AUTHOR_SEPARATOR: str = ', '
# The application named as the creator of the file
CREATOR: str = 'BookReviver'
# The option of djvused that reads and writes its strings in UTF-8, and the one that saves the file it changed
UTF8_OPTION: str = '-u'
SAVE_OPTION: str = '-s'
# The command of djvused that lists the components, and the line that ends the metadata a script gives ``set-meta``
LIST_PAGES: str = 'ls'
META_END: str = '.'
# A page of the document as ``djvused -e ls`` lists it: its number, its kind, its size and the name of its component
PAGE_LINE: re.Pattern[str] = re.compile(r'^\s*(\d+)\s+P\s+\d+\s+(\S+)')


class DjvuMetadata(enum.StrEnum):
    """Keys of the metadata of a DjVu document, which take the names of the fields of a BibTeX entry."""

    TITLE = 'title'
    AUTHOR = 'author'
    SUBJECT = 'subject'
    LANGUAGE = 'language'
    CREATOR = 'creator'


@frozen(kw_only=True)
class DjvuBindingTools:
    """The command-line tools a book is bound in DjVu with, and how long a call of one may run.

    :ivar pdf2djvu: The ``pdf2djvu`` tool, which turns the PDF of the book into a DjVu document.
    :ivar djvused: The ``djvused`` tool of DjVuLibre, which writes the metadata and the titles of the pages.
    :ivar timeout_s: Seconds a call of a tool may run before the binding fails.
    """

    pdf2djvu: Path
    djvused: Path
    timeout_s: int

    @classmethod
    def locate(cls, *, timeout_s: int) -> Self | None:
        """Find the tools on the PATH.

        :param timeout_s: Seconds a call of a tool may run.
        :type timeout_s: int
        :returns: The tools, or None when either of them is not installed.
        :rtype: Self | None
        """
        pdf2djvu, djvused = shutil.which('pdf2djvu'), shutil.which('djvused')
        if pdf2djvu is None or djvused is None:
            return None
        return cls(pdf2djvu=Path(pdf2djvu), djvused=Path(djvused), timeout_s=timeout_s)

    def convert(self, pdf: Path, target: Path, dpi: int) -> None:
        """Turn a PDF into a bundled DjVu document with the text of its pages, and without metadata or titles.

        :param pdf: The PDF.
        :type pdf: Path
        :param target: Path of the DjVu document.
        :type target: Path
        :param dpi: The resolution the pages are rendered at.
        :type dpi: int
        :raises subprocess.SubprocessError: If the tool fails or runs past the timeout.
        """
        arguments: list[str | Path] = [
            '--quiet',
            '--no-metadata',
            '--no-page-titles',
            f'--dpi={dpi}',
            f'--output={target}',
            pdf,
        ]
        subprocess.run([self.pdf2djvu, *arguments], check=True, capture_output=True, timeout=self.timeout_s)

    def edit(self, target: Path, script: str) -> str:
        """Run a script of ``djvused`` on a document, its strings in UTF-8, and save what it changed.

        :param target: The DjVu document.
        :type target: Path
        :param script: The commands, one a line.
        :type script: str
        :returns: What the script printed.
        :rtype: str
        :raises subprocess.SubprocessError: If the tool fails or runs past the timeout.
        """
        arguments: list[str | Path] = [UTF8_OPTION, target, '-e', script, SAVE_OPTION]
        done = subprocess.run([self.djvused, *arguments], check=True, capture_output=True, timeout=self.timeout_s)
        return done.stdout.decode()

    @staticmethod
    def quoted(text: str) -> str:
        """Write a text as a string of a script of ``djvused``, between double quotes.

        :param text: The text.
        :type text: str
        :returns: The quoted string, its quotes, backslashes and line breaks escaped as in C, which JSON writes alike.
        :rtype: str
        """
        return json.dumps(text, ensure_ascii=False)


class DjvuBinder(BookBinder):
    """Binds the pages set in type into one DjVu document, through the PDF of the book."""

    def __init__(self, *, tools: DjvuBindingTools) -> None:
        """Keep the tools.

        :param tools: The tools.
        :type tools: DjvuBindingTools
        """
        self._tools = tools
        self._pdf = PdfBinder()

    @override
    async def bind(self, pages: Sequence[BoundPage], details: BookDetails, identifier: str, target: Path) -> None:
        """Bind the book as a PDF, turn it into a DjVu document and describe the book in it.

        :param pages: The pages of the book in book order.
        :type pages: Sequence[BoundPage]
        :param details: The description of the book.
        :type details: BookDetails
        :param identifier: A name every edition of the book carries, which DjVu metadata has no field for.
        :type identifier: str
        :param target: Path of the file to write.
        :type target: Path
        :raises ValueError: If no page is given.
        :raises subprocess.SubprocessError: If a tool fails or runs past the timeout.
        """
        if not pages:
            raise ValueError(NO_PAGES)
        settings = [PageSetting.from_data(json.loads(page.setting.read_text(encoding='utf-8'))) for page in pages]
        with tempfile.TemporaryDirectory() as directory:
            pdf = Path(directory) / PDF_NAME
            await self._pdf.bind(pages, details, identifier, pdf)
            await to_thread.run_sync(self._tools.convert, pdf, target, max(ceil(setting.dpi) for setting in settings))
        authors = [person.name for person in details.contributors if person.role is ContributorRole.AUTHOR]
        metadata = {
            DjvuMetadata.TITLE: details.title,
            DjvuMetadata.AUTHOR: AUTHOR_SEPARATOR.join(authors),
            DjvuMetadata.SUBJECT: details.subtitle,
            DjvuMetadata.LANGUAGE: language_tag(details.languages[0]) if details.languages else '',
            DjvuMetadata.CREATOR: CREATOR,
        }
        lines = ''.join(f'{key} {self._tools.quoted(value)}\n' for key, value in metadata.items() if value)
        await to_thread.run_sync(self._tools.edit, target, f'set-meta\n{lines}{META_END}\n')


class DjvuPageTitles(PageLabelWriter):
    """Writes the labels of a book as the titles of the pages of its DjVu document."""

    def __init__(self, *, tools: DjvuBindingTools) -> None:
        """Keep the tools.

        :param tools: The tools, of which ``djvused`` writes the titles.
        :type tools: DjvuBindingTools
        """
        self._tools = tools

    @override
    async def write(self, target: Path, labeling: BookLabeling) -> None:
        """Title every page with the label the page label rules give it, and a page without one by its component.

        :param target: The DjVu document.
        :type target: Path
        :param labeling: The numbering of the book, of which the rules are written.
        :type labeling: BookLabeling
        :raises ValueError: If the rules name a page the document does not have.
        :raises subprocess.SubprocessError: If ``djvused`` fails or runs past the timeout.
        """
        listed = await to_thread.run_sync(self._tools.edit, target, LIST_PAGES)
        components = [found.group(2) for line in listed.splitlines() if (found := PAGE_LINE.match(line))]
        if any(rule.first_index >= len(components) for rule in labeling.rules):
            err_msg = f'The numbering names a page past the {len(components)} pages of {target.name}.'
            raise ValueError(err_msg)
        labels = rule_labels(labeling.rules, len(components))
        script = ''.join(
            f'select {number}\nset-page-title {self._tools.quoted(label or component)}\n'
            for number, (label, component) in enumerate(zip(labels, components, strict=True), 1)
        )
        await to_thread.run_sync(self._tools.edit, target, script)
