"""The book bound as one DjVu file from the pages the Typesetting stage set, through its PDF and ``pdf2djvu``.

``pdf2djvu`` turns a PDF into a bundled DjVu document page for page: it renders each page at a resolution it is given
and separates the type, which it encodes as a JB2 mask, from the pictures, which it encodes as IW44 layers, and it
writes the text of each page as its hidden text, so a reader can search and copy it. The book is bound as a PDF first,
as ``PdfBinder`` writes it, in a temporary directory, and converted at the resolution of the pages it was set from, the
highest of them within the range pdf2djvu renders at, so the type is drawn as finely as the scans were read. The
document gets the title, the authors, the subject and the first language of the book as its metadata, which
``djvused`` writes, since a PDF keeps its language apart from its metadata and pdf2djvu does not copy it.

A DjVu document keeps the numbering of a book as the titles of its pages, which a viewer shows and goes to.
``DjvuPageTitles`` writes the label the page label rules give each page, and gives a page no rule names the name of
its component, which is the title a page has when none is set. Both tools are run as ``djvu.py`` runs DjVuLibre: one
``subprocess.run`` with a list of arguments, no shell, a timeout and the exit status checked, in a worker thread.
A tool that fails or hangs fails the job of the binding, which the log of the server records.
"""

import enum
import json
import logging
import re
import shutil
import subprocess
import tempfile
from math import ceil
from pathlib import Path
from typing import TYPE_CHECKING, Self, override

from anyio import to_thread
from attrs import frozen

from bookreviver.adapters.imaging.pdf_binder import AUTHOR_SEPARATOR, CREATOR, PdfBinder
from bookreviver.domain.page_label_rules import rule_labels
from bookreviver.domain.typesetting import PageSetting
from bookreviver.ports.imaging import NO_PAGES, BookBinder, PageLabelWriter

if TYPE_CHECKING:
    from collections.abc import Sequence

    from bookreviver.domain.books import BookDetails
    from bookreviver.domain.page_label_rules import BookLabeling
    from bookreviver.ports.imaging import BoundPage

logger = logging.getLogger(__name__)

PDF_NAME: str = 'book.pdf'
# The file djvused reads its script from, which, unlike one argument, has no limit of length
SCRIPT_NAME: str = 'script.djvused'
SCRIPT_OPTION: str = '-f'
# The resolutions pdf2djvu renders a page at, which it refuses outside
MIN_DPI: int = 72
MAX_DPI: int = 6000
# The option of djvused that reads and writes its strings in UTF-8, and the one that saves the file it changed
UTF8_OPTION: str = '-u'
SAVE_OPTION: str = '-s'
# The command of djvused that lists the components, and the line that ends the metadata a script gives ``set-meta``
LIST_PAGES: str = 'ls'
META_END: str = '.'
QUOTE: str = '"'
# A character a string of djvused writes as an escape: the quote and the backslash, and every control character
ESCAPED: re.Pattern[str] = re.compile(r'["\\\x00-\x1f\x7f]')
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
        self._run(self.pdf2djvu, arguments)

    def edit(self, target: Path, script: str) -> str:
        """Run a script of ``djvused`` on a document, its strings in UTF-8, and save what it changed.

        The script is given as a file, since the titles of the pages of a long book pass the length Linux allows one
        argument.

        :param target: The DjVu document.
        :type target: Path
        :param script: The commands, one a line.
        :type script: str
        :returns: What the script printed.
        :rtype: str
        :raises subprocess.SubprocessError: If the tool fails or runs past the timeout.
        """
        with tempfile.TemporaryDirectory() as directory:
            commands = Path(directory) / SCRIPT_NAME
            commands.write_text(script, encoding='utf-8')
            arguments: list[str | Path] = [UTF8_OPTION, target, SCRIPT_OPTION, commands, SAVE_OPTION]
            return self._run(self.djvused, arguments)

    def _run(self, tool: Path, arguments: Sequence[str | Path]) -> str:
        """Run a tool, and log what it said when it fails, which the error alone does not carry.

        :param tool: The tool.
        :type tool: Path
        :param arguments: Its arguments.
        :type arguments: Sequence[str | Path]
        :returns: What the tool printed.
        :rtype: str
        :raises subprocess.SubprocessError: If the tool fails or runs past the timeout.
        """
        try:
            done = subprocess.run([tool, *arguments], check=True, capture_output=True, timeout=self.timeout_s)
        except subprocess.CalledProcessError as error:
            logger.warning('%s failed: %s', tool.name, error.stderr.decode(errors='replace').strip())
            raise
        return done.stdout.decode()

    @staticmethod
    def quoted(text: str) -> str:
        """Write a text as a string of a script of ``djvused``, between double quotes.

        :param text: The text.
        :type text: str
        :returns: The quoted string, its quote, its backslashes and its control characters escaped in octal as in C.
        :rtype: str
        """
        return QUOTE + ESCAPED.sub(lambda found: f'\\{ord(found[0]):03o}', text) + QUOTE


class DjvuBinder(BookBinder):
    """Binds the pages set in type into one DjVu document, through the PDF of the book."""

    def __init__(self, *, tools: DjvuBindingTools) -> None:
        """Keep the tools.

        :param tools: The tools.
        :type tools: DjvuBindingTools
        """
        self._tools = tools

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
        del identifier
        await to_thread.run_sync(self._bind, pages, details, target)

    def _bind(self, pages: Sequence[BoundPage], details: BookDetails, target: Path) -> None:
        """Write the document, which blocks, so the caller runs it in a worker thread.

        :param pages: The pages of the book in book order.
        :type pages: Sequence[BoundPage]
        :param details: The description of the book.
        :type details: BookDetails
        :param target: Path of the file to write.
        :type target: Path
        """
        settings = [PageSetting.from_data(json.loads(page.setting.read_text(encoding='utf-8'))) for page in pages]
        dpi = min(max(MIN_DPI, *(ceil(setting.dpi) for setting in settings)), MAX_DPI)

        with tempfile.TemporaryDirectory() as directory:
            pdf = Path(directory) / PDF_NAME
            PdfBinder.write(pages, details, pdf)
            self._tools.convert(pdf, target, dpi)

        metadata = {
            DjvuMetadata.TITLE: details.title,
            DjvuMetadata.AUTHOR: AUTHOR_SEPARATOR.join(details.authors),
            DjvuMetadata.SUBJECT: details.subtitle,
            DjvuMetadata.LANGUAGE: details.language_tag,
            DjvuMetadata.CREATOR: CREATOR,
        }

        lines = ''.join(f'{key} {self._tools.quoted(value)}\n' for key, value in metadata.items() if value)
        self._tools.edit(target, f'set-meta\n{lines}{META_END}\n')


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
