"""The records of the current version of each stage of a page, written when a stage gets a result or loses it.

A page version never knows whether it is current: the ``PageStage`` record of its stage does. The record is written
here when a run makes a version current, when the user chooses one, when a stage falls back on an earlier result of
its own, when it fails and when it has no result any longer. Whether a record is up to date is no business of these
writes: ``StageUpkeep`` judges the records of a change against the inputs of their stages when the change commits. An
operation that changes an input of a stage writes that input and names its cause in ``stale_reason`` of the repository
of the records, which decides nothing about freshness. A write here that the operation named no cause for names the
earlier result that changed, and a stale record that falls back on an earlier result of its own takes the cause of the
operation that took its result away. A version that is made current is accepted under the inputs of the change that
writes it, which the upkeep records as the basis of the record, and a record that failed stays failed until a run
gives the stage a version again.

Every method takes the ``BookRepositories`` of the transaction it runs in, so it is called from the work of
``Book.change`` and opens no transaction of its own. It is synchronous, like the work that calls it, and announces
nothing: the browser is told that the stages changed once the transaction committed.
"""

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from attrs import evolve

from bookreviver.domain.stages import PageStage, PageStageKey, StageState, StaleReason

if TYPE_CHECKING:
    from bookreviver.domain.ids import PageId, PageVersionId, RecipeId, StepId
    from bookreviver.domain.stages import Stage
    from bookreviver.ports.persistence import BookRepositories


class StageRecords:
    """Writes the stage records of pages inside the transaction of the caller."""

    def set_head(
        self,
        repos: BookRepositories,
        key: PageStageKey,
        *,
        head_version_id: PageVersionId,
        recipe_id: RecipeId | None,
        through_step_id: StepId | None = None,
    ) -> PageStage:
        """Make a version the current one of a stage, accepted under the inputs the stage has when the change commits.

        The record is written with no basis, which the upkeep of the book fills with what the inputs give once the work
        of the change is done. The later stages of the page read the new version, so the upkeep finds them out of date
        by itself.

        :param repos: Repositories of the transaction the caller runs in.
        :type repos: BookRepositories
        :param key: Page and stage whose record changes.
        :type key: PageStageKey
        :param head_version_id: Version that becomes the current one.
        :type head_version_id: PageVersionId
        :param recipe_id: Recipe the page was processed by, or None for a version no recipe made.
        :type recipe_id: RecipeId | None
        :param through_step_id: The step of the recipe the version is the result of when the run stopped before
                             the last step that is on, or None when it went through all of them.
        :type through_step_id: StepId | None
        :returns: The record of the stage in its new state.
        :rtype: PageStage
        """
        record = PageStage(
            page_id=key.page_id,
            stage=key.stage,
            recipe_id=recipe_id,
            head_version_id=head_version_id,
            state=StageState.FRESH,
            through_step_id=through_step_id,
            updated_at=datetime.now(UTC),
        )

        if repos.page_stages.stale_reason is None:
            repos.page_stages.stale_reason = StaleReason.UPSTREAM

        repos.page_stages.save(record)
        return record

    def stand_on(
        self,
        repos: BookRepositories,
        key: PageStageKey,
        *,
        head_version_id: PageVersionId,
        through_step_id: StepId | None,
    ) -> PageStage:
        """Stand a stage on an earlier version of its own chain, which the stage is not accepted on.

        The result the stage was accepted with is gone, as after the clear of a step, and the stage falls back on what
        an earlier step made. The record keeps its recipe and its basis, the inputs of the result that is gone, so the
        upkeep of the book finds it out of date until the stage is run again.

        :param repos: Repositories of the transaction the caller runs in.
        :type repos: BookRepositories
        :param key: Page and stage whose record changes.
        :type key: PageStageKey
        :param head_version_id: The earlier version the stage stands on.
        :type head_version_id: PageVersionId
        :param through_step_id: The step of the recipe the version is the result of, or None when it is the last one
                                that is on.
        :type through_step_id: StepId | None
        :returns: The record of the stage in its new state.
        :rtype: PageStage
        :raises NotFoundError: If the stage has no record on the page.
        """
        previous = repos.page_stages.get(key)
        # A clear can remove an already stale head. Its reason belongs to
        # the discarded result, even if the replacement is also stale.
        record = evolve(
            previous,
            stale_reason=repos.page_stages.stale_reason if previous.state is StageState.STALE else None,
            head_version_id=head_version_id,
            through_step_id=through_step_id,
            updated_at=datetime.now(UTC),
        )
        repos.page_stages.save(record)
        return record

    def clear(self, repos: BookRepositories, key: PageStageKey) -> None:
        """Remove the record of a stage of a page that has no current version of its own any longer.

        The later stages of the page read another version now, which the upkeep of the book finds by itself, and the
        record of a stage the page never had is nothing to remove.

        :param repos: Repositories of the transaction the caller runs in.
        :type repos: BookRepositories
        :param key: Page and stage whose record is removed.
        :type key: PageStageKey
        """
        if repos.page_stages.find(key) is None:
            return
        if repos.page_stages.stale_reason is None:
            repos.page_stages.stale_reason = StaleReason.UPSTREAM
        repos.page_stages.delete(key)

    def mark_failed(
        self, repos: BookRepositories, page_id: PageId, stage: Stage, *, recipe_id: RecipeId | None
    ) -> None:
        """Record that a stage failed on a page, keeping the version that was current before.

        :param repos: Repositories of the transaction the caller runs in.
        :type repos: BookRepositories
        :param page_id: Page whose stage failed.
        :type page_id: PageId
        :param stage: The stage.
        :type stage: Stage
        :param recipe_id: Recipe that failed.
        :type recipe_id: RecipeId | None
        """
        previous = repos.page_stages.find(PageStageKey(page_id, stage))
        record = PageStage(
            page_id=page_id,
            stage=stage,
            recipe_id=recipe_id,
            head_version_id=None if previous is None else previous.head_version_id,
            state=StageState.FAILED,
            through_step_id=None if previous is None else previous.through_step_id,
            basis_id=None if previous is None else previous.basis_id,
            updated_at=datetime.now(UTC),
        )
        repos.page_stages.save(record)
