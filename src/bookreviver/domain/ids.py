"""Identifiers that the type checkers keep apart.

Every entity is identified by a random UUID the domain assigns, except a page version. A version is identified by a
hash of what produced it, so equal work gets the same identifier and finds its cached result, and that identifier is a
string of hexadecimal digits. The directory of a book is named by the library entry of the book, which keeps the name
the storage made the directory under.
"""

from typing import NewType
from uuid import UUID

AccountId = NewType('AccountId', UUID)
BookId = NewType('BookId', UUID)
SourceId = NewType('SourceId', UUID)
ScanId = NewType('ScanId', UUID)
PageId = NewType('PageId', UUID)
PaginationSectionId = NewType('PaginationSectionId', UUID)
PageVersionId = NewType('PageVersionId', str)
JobId = NewType('JobId', UUID)
RecipeId = NewType('RecipeId', UUID)
RecipeProfileId = NewType('RecipeProfileId', UUID)
StepId = NewType('StepId', UUID)
PageHistoryEntryId = NewType('PageHistoryEntryId', UUID)
ChangeBatchId = NewType('ChangeBatchId', UUID)
EditionId = NewType('EditionId', UUID)
StorageKey = NewType('StorageKey', str)
BookDirectoryName = NewType('BookDirectoryName', str)
