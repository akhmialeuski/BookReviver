"""One batch of changes to the settings and the edits of several pages, which the history takes back in one action.

A run that takes the work of the pages away, a value set for several pages, a value set for the odd pages, the even
pages or a group, and a carry-over of a shape write the same thing: a layer of a step on many pages, each change in the
history with the same batch and the source that made it. A replacement of the type of a step writes one change of the
type into the history of each page that keeps something of the step, under a batch as well. A state with neither a
setting nor an edit left is deleted. The batch opens no transaction. It is built inside the
work of ``Book.change`` from the repositories of that work, and every method is synchronous and writes through them.
The upkeep of the book finds the stages stale when the change of the use case that owns the work commits.
"""

from typing import TYPE_CHECKING
from uuid import uuid4

from attrs import evolve

from bookreviver.domain.history import PageHistoryEntry
from bookreviver.domain.ids import ChangeBatchId
from bookreviver.domain.page_steps import StepLayer
from bookreviver.domain.stages import StaleReason

if TYPE_CHECKING:
    from collections.abc import Sequence
    from datetime import datetime

    from bookreviver.domain.history import ChangeSource
    from bookreviver.domain.ids import PageId
    from bookreviver.domain.metadata import MetadataMap
    from bookreviver.domain.page_steps import PageStepState
    from bookreviver.domain.recipes import StepTypeChange
    from bookreviver.domain.stages import Stage
    from bookreviver.domain.step_values import StepValues
    from bookreviver.ports.persistence import BookRepositories


# The layers a page changes for a step, which a run that drops the work empties, in the order the history of the page
# records them
WORK_LAYERS: tuple[StepLayer, ...] = (StepLayer.SETTINGS, StepLayer.HAND)


class PageBatch:
    """Writes a layer of the state of a step on several pages and collects the changes it makes under one batch.

    :ivar batch_id: The batch every change written through this object belongs to.
    """

    def __init__(self, *, repos: BookRepositories, source: ChangeSource, moment: datetime) -> None:
        """Write through the repositories of one transaction, as one source, at one moment.

        :param repos: Repositories of the work of the use case, whose transaction makes the batch durable when it ends.
        :type repos: BookRepositories
        :param source: What makes the changes of the batch.
        :type source: ChangeSource
        :param moment: When the layers are set, which stamps the states and the changes.
        :type moment: datetime
        """
        self.batch_id = ChangeBatchId(uuid4())
        self._repos = repos
        self._source = source
        self._moment = moment
        self._changes: list[PageHistoryEntry] = []

    def write(self, state: PageStepState, layer: StepLayer, content: MetadataMap | None) -> PageStepState:
        """Set a layer of the state of a step on a page, storing the state and keeping the change.

        A use case that sets several layers of one state passes each call the state the call before returned.

        :param state: The state as it is stored, or an empty one for a page that has none yet.
        :type state: PageStepState
        :param layer: The layer to set.
        :type layer: StepLayer
        :param content: The content the layer has from now on, or None to empty it.
        :type content: MetadataMap | None
        :returns: The state with the layer set, which is ``state`` itself when the layer already held the content and
                  nothing is written. A state with nothing left is deleted, and is returned empty.
        :rtype: PageStepState
        :raises ConflictError: For the layer of what the automatic run found, which no state keeps yet.
        """
        changed = state.with_layer(layer, content, self._moment)
        if changed.layer(layer) == state.layer(layer):
            return state
        if changed.is_empty:
            self._repos.page_step_states.delete(state.key)
        else:
            self._repos.page_step_states.save(changed)
        self._changes.append(
            evolve(PageHistoryEntry.between(state, changed, layer, self._source), batch_id=self.batch_id)
        )
        return changed

    def write_values(self, values: StepValues, params: MetadataMap, pages: Sequence[PageId]) -> StepValues:
        """Set the fields the odd pages, the even pages or a group change for a step, and keep the change for each page.

        The values are stored once, and so is the change, which the history of each page that takes them names, so the
        page shows the change and an undo from any of them takes it back.

        :param values: The values as they are stored, or empty ones for a part of the pages that has none yet.
        :type values: StepValues
        :param params: The fields the part changes from now on, which are none to take them all back.
        :type params: MetadataMap
        :param pages: The pages whose history keeps the change, which are those the change reaches.
        :type pages: Sequence[PageId]
        :returns: The values after the change, which are ``values`` itself when they already held ``params`` and nothing
                  is written. Values with no field left are deleted, and are returned empty.
        :rtype: StepValues
        """
        if params == values.params:
            return values
        changed = evolve(values, params=params, updated_at=self._moment)
        if changed.is_empty:
            self._repos.step_values.delete(values.key)
        else:
            self._repos.step_values.save(changed)
        self._changes.extend(
            evolve(change, batch_id=self.batch_id)
            for change in PageHistoryEntry.of_values(pages, values, changed, self._source)
        )
        return changed

    def write_type(self, stage: Stage, change: StepTypeChange, before: str, pages: Sequence[PageId]) -> None:
        """Keep the replacement of the type of a step for each page whose history keeps it, as one change.

        The recipes store the type, which the caller has replaced, so only the change is kept here.

        :param stage: Stage of the step.
        :type stage: Stage
        :param change: The step, its new type and when it was replaced.
        :type change: StepTypeChange
        :param before: Key of the processor that was the type of the step.
        :type before: str
        :param pages: The pages whose history keeps the change.
        :type pages: Sequence[PageId]
        """
        self._changes.extend(
            evolve(entry, batch_id=self.batch_id, source=self._source)
            for entry in PageHistoryEntry.of_type(pages, stage, change, before)
        )

    def clear_work(self, state: PageStepState) -> PageStepState:
        """Empty the settings and the manual edit of the state, which is the work of the page for the step.

        :param state: The state as it is stored.
        :type state: PageStepState
        :returns: The state with both layers empty, which is deleted when nothing else is left in it.
        :rtype: PageStepState
        """
        for layer in WORK_LAYERS:
            state = self.write(state, layer, None)
        return state

    def flush(self) -> Sequence[PageHistoryEntry]:
        """Add the changes of the batch to the history, which numbers them, and forget them.

        It writes in the transaction of the caller and opens none.

        :returns: The changes as stored, in the order they were written.
        :rtype: Sequence[PageHistoryEntry]
        """
        if self._changes and self._repos.page_stages.stale_reason is None:
            self._repos.page_stages.stale_reason = StaleReason.EDIT
        added = self._repos.page_history.add_many(self._changes)
        self._changes = []
        return added
