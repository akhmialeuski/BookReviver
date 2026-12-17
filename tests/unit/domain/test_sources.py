"""Tests for the sources of a book: the types of the files, the files of the system and the paths of an upload."""

from typing import NamedTuple

import pytest

from bookreviver.domain.errors import UploadProblem, UploadRejectedError
from bookreviver.domain.sources import FileType, SourceKind, SystemFile, UploadPath

EXPECTED_ARG: str = 'expected'

DJVU_NAME: str = 'book.djvu'


class ParsedPathCase(NamedTuple):
    """A path a client sent, and what the domain makes of it.

    :ivar raw: Path as sent.
    :ivar path: The checked path as a string.
    :ivar name: The file name, the last segment.
    :ivar folders: The folders above the file, outermost first.
    """

    raw: str
    path: str
    name: str
    folders: tuple[str, ...]


class RefusedPathCase(NamedTuple):
    """A path a client sent that is refused, and why.

    :ivar raw: Path as sent.
    :ivar problem: The rule the path breaks.
    """

    raw: str
    problem: UploadProblem


class TestFileType:
    """Tests for FileType.from_name()."""

    @pytest.mark.parametrize(
        ('name', EXPECTED_ARG),
        [
            ('book.PDF', FileType.PDF),
            ('scan_001.tif', FileType.TIFF),
            ('scan.TIFF', FileType.TIFF),
            ('page.jpeg', FileType.JPEG),
            ('page.png', FileType.PNG),
            ('page.jp2', FileType.JPEG_2000),
            ('page.J2K', FileType.JPEG_2000),
            (DJVU_NAME, FileType.DJVU),
            ('book.djv', FileType.DJVU),
            ('notes.txt', None),
            ('no-suffix', None),
        ],
    )
    def test_detects_type_by_suffix(self, name: str, expected: FileType | None) -> None:
        """Verify the suffix decides the type, case-insensitively, and unknown suffixes give None.

        :param name: File name to classify.
        :type name: str
        :param expected: Type the name must give, or None for an unaccepted suffix.
        :type expected: FileType | None
        """
        assert FileType.from_name(name) == expected

    @pytest.mark.parametrize(
        ('file_type', 'kind'),
        [
            (FileType.PDF, SourceKind.PDF),
            (FileType.DJVU, SourceKind.DJVU),
            (FileType.TIFF, SourceKind.IMAGE),
            (FileType.JPEG, SourceKind.IMAGE),
            (FileType.JPEG_2000, SourceKind.IMAGE),
            (FileType.PNG, SourceKind.IMAGE),
        ],
    )
    def test_source_kind(self, file_type: FileType, kind: SourceKind) -> None:
        """Verify a PDF and a DjVu file make a source of their own kind, and every image type makes an image source.

        :param file_type: Accepted file type.
        :type file_type: FileType
        :param kind: Source kind the file type must make.
        :type kind: SourceKind
        """
        assert file_type.source_kind == kind


class TestSystemFile:
    """Tests for SystemFile.matches()."""

    @pytest.mark.parametrize(
        ('name', EXPECTED_ARG),
        [
            ('Thumbs.db', True),
            ('THUMBS.DB', True),
            ('desktop.ini', True),
            ('.DS_Store', True),
            ('._001.tif', True),
            ('vol1/Thumbs.db', True),
            ('vol1\\scans\\.DS_Store', True),
            ('vol1/._001.tif', True),
            ('001.tif', False),
            ('thumbs.db.pdf', False),
            ('my.DS_Store.png', False),
            ('vol.1/001.tif', False),
            ('Thumbs.db/001.tif', False),
            ('a._b.tif', False),
        ],
        ids=[
            'thumbs',
            'thumbs-upper-case',
            'desktop-ini',
            'ds-store',
            'apple-double',
            'thumbs-in-folder',
            'ds-store-in-backslash-folder',
            'apple-double-in-folder',
            'scan',
            'longer-name',
            'name-inside-a-longer-one',
            'dot-in-folder',
            'system-name-as-folder',
            'prefix-not-at-start',
        ],
    )
    def test_matches_the_name_of_the_file_and_not_its_folders(self, *, name: str, expected: bool) -> None:
        """Verify a system file is found by its last path segment in any letter case, and a folder name never matches.

        :param name: File name or relative path to classify.
        :type name: str
        :param expected: Whether the name is a system file.
        :type expected: bool
        """
        assert SystemFile.matches(name) is expected

    def test_every_member_has_a_label(self) -> None:
        """Verify every known system file says what it is, as the interface shows it to the user."""
        assert all(member.label for member in SystemFile)


class TestUploadPath:
    """Tests for UploadPath.parse() and the members of the path it returns."""

    @pytest.mark.parametrize(
        'case',
        [
            ParsedPathCase(raw='001.tif', path='001.tif', name='001.tif', folders=()),
            ParsedPathCase(raw='vol1/001.tif', path='vol1/001.tif', name='001.tif', folders=('vol1',)),
            ParsedPathCase(
                raw='book\\vol1\\001.tif', path='book/vol1/001.tif', name='001.tif', folders=('book', 'book/vol1')
            ),
            ParsedPathCase(
                raw='Том первый/001.tif', path='Том первый/001.tif', name='001.tif', folders=('Том первый',)
            ),
            ParsedPathCase(raw='vol.1/.hidden', path='vol.1/.hidden', name='.hidden', folders=('vol.1',)),
            ParsedPathCase(raw='ab:c.tif', path='ab:c.tif', name='ab:c.tif', folders=()),
        ],
        ids=['bare-name', 'folder', 'backslashes', 'non-latin-folder', 'dots-inside-names', 'colon-after-two-letters'],
    )
    def test_keeps_a_relative_path_with_slashes(self, case: ParsedPathCase) -> None:
        """Verify a path inside the chosen directory is kept as it is, with ``/`` between its segments.

        :param case: A path as sent, and what it must become.
        :type case: ParsedPathCase
        """
        path = UploadPath.parse(case.raw)

        assert (str(path), path.name, path.folders) == (case.path, case.name, case.folders)

    @pytest.mark.parametrize(
        'case',
        [
            RefusedPathCase(raw='', problem=UploadProblem.EMPTY_NAME),
            RefusedPathCase(raw='.', problem=UploadProblem.EMPTY_NAME),
            RefusedPathCase(raw='..', problem=UploadProblem.EMPTY_NAME),
            RefusedPathCase(raw='vol1/', problem=UploadProblem.EMPTY_NAME),
            RefusedPathCase(raw='vol1/..', problem=UploadProblem.EMPTY_NAME),
            RefusedPathCase(raw='../001.tif', problem=UploadProblem.UNSAFE_PATH),
            RefusedPathCase(raw='vol1/../../001.tif', problem=UploadProblem.UNSAFE_PATH),
            RefusedPathCase(raw='vol1\\..\\001.tif', problem=UploadProblem.UNSAFE_PATH),
            RefusedPathCase(raw='./001.tif', problem=UploadProblem.UNSAFE_PATH),
            RefusedPathCase(raw='/etc/001.tif', problem=UploadProblem.UNSAFE_PATH),
            RefusedPathCase(raw='\\\\server\\share\\001.tif', problem=UploadProblem.UNSAFE_PATH),
            RefusedPathCase(raw='C:\\scans\\001.tif', problem=UploadProblem.UNSAFE_PATH),
            RefusedPathCase(raw='c:/001.tif', problem=UploadProblem.UNSAFE_PATH),
            RefusedPathCase(raw='C:001.tif', problem=UploadProblem.UNSAFE_PATH),
            RefusedPathCase(raw='vol1//001.tif', problem=UploadProblem.UNSAFE_PATH),
            RefusedPathCase(raw='vol1/00\x001.tif', problem=UploadProblem.UNSAFE_PATH),
        ],
        ids=[
            'empty',
            'dot',
            'dot-dot',
            'trailing-slash',
            'folder-dot-dot',
            'parent-first',
            'parent-twice',
            'parent-with-backslashes',
            'current-folder',
            'absolute',
            'unc',
            'drive-letter',
            'drive-letter-lower-case',
            'drive-relative',
            'empty-segment',
            'control-character',
        ],
    )
    def test_refuses_a_path_that_names_no_file_or_leaves_its_folder(self, case: RefusedPathCase) -> None:
        """Verify an empty name is refused as such, and every path that could leave the folder as unsafe.

        :param case: A path as sent, and the rule it breaks.
        :type case: RefusedPathCase
        """
        with pytest.raises(UploadRejectedError) as error:
            UploadPath.parse(case.raw)

        assert error.value.problem is case.problem
