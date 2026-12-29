"""Seeding the current version of a stage of a page directly, for the tests that read what a stage reads on a page."""

from typing import TYPE_CHECKING

from attrs import evolve, field, frozen

from bookreviver.domain.images import Rendition, Renditions
from bookreviver.domain.stages import StageState
from bookreviver.domain.versions import VersionState
from tests.harness.builders.domain import make_page_stage, make_page_version

if TYPE_CHECKING:
    from bookreviver.domain.books import BookRecord
    from bookreviver.domain.ids import BookId
    from bookreviver.domain.metadata import MetadataMap
    from bookreviver.domain.stages import PageStageKey
    from bookreviver.domain.versions import PageVersion
    from bookreviver.ports.persistence import BookRepositories
    from tests.harness.adapters.database import LocatedBookDatabases


@frozen
class HeadSeed:
    """What a seeded current version of a stage holds, and how it and its stage stand.

    :ivar ready: Whether the files of the version are published.
    :ivar full: The format of the full image of the version.
    :ivar data: What the version holds.
    :ivar state: The state of the record of the stage that names it.
    """

    ready: bool = True
    full: Rendition = Rendition.FULL_JPEG
    data: MetadataMap = field(factory=dict)
    state: StageState = StageState.FRESH


# A finished, up to date version with published files that holds nothing
FRESH_HEAD: HeadSeed = HeadSeed()


async def seed_head(
    book_id: BookId,
    key: PageStageKey,
    *,
    after: PageVersion,
    seed: HeadSeed = FRESH_HEAD,
    databases: LocatedBookDatabases,
) -> PageVersion:
    """Commit a version of a stage that reads another version, and the record of the stage that names it as current.

    :param book_id: Identifier of the book of the page.
    :type book_id: BookId
    :param key: The page and the stage the version and the record belong to.
    :type key: PageStageKey
    :param after: The version the new one reads, which an earlier stage made.
    :type after: PageVersion
    :param seed: What the new version holds and how it and its stage stand.
    :type seed: HeadSeed
    :param databases: Opens the databases of the books of the test.
    :type databases: LocatedBookDatabases
    :returns: The version, which is the current one of the stage.
    :rtype: PageVersion
    """
    version = evolve(
        make_page_version(page_id=key.page_id),
        stage=key.stage,
        input_id=after.id,
        renditions=Renditions(ready=seed.ready, full=seed.full),
        state=VersionState.READY,
        data=seed.data,
    )

    def save_head(repos: BookRepositories, _book_record: BookRecord) -> None:
        """Add the version and save the record of the stage that names it as current.

        :param repos: Repositories of the transaction.
        :type repos: BookRepositories
        :param _book_record: Record of the book, which the work does not need.
        :type _book_record: BookRecord
        """
        repos.page_versions.add(version)
        repos.page_stages.save(
            make_page_stage(page_id=key.page_id, stage=key.stage, head_version_id=version.id, state=seed.state)
        )

    await databases.open(book_id).change(save_head)
    return version
