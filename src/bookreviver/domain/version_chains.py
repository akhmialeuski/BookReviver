"""Which page versions nothing needs any more, worked out from the inputs the versions read.

A page version reads the version before it, its input, so the versions of a page form chains, and the current version
of a stage, its head, needs every version in its chain to show where its image came from and to be remade from. A
version that is not eligible to go, or is a base version, stays, and so does every version it reads. A version that
stays keeps the versions of its chain whatever their age, because deleting an input would leave the version that reads
it without one: the database sets the input of the survivor to none, and the survivor would look like a base version
that nothing may ever delete.

The same chains tell which versions go with the versions of one step of a recipe, which each version names, when the
step is cleared on a page.

The rule is the same for every adapter of the persistence ports, so it is written once here, over plain identifiers.
"""

from collections import defaultdict, deque
from typing import TYPE_CHECKING, Self

from attrs import frozen

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping, Sequence

    from bookreviver.domain.ids import PageVersionId
    from bookreviver.domain.recipes import Step
    from bookreviver.domain.stages import Stage
    from bookreviver.domain.versions import PageVersion


def collectable_versions(
    inputs: Mapping[PageVersionId, PageVersionId | None],
    *,
    eligible: Collection[PageVersionId],
    heads: Collection[PageVersionId],
) -> set[PageVersionId]:
    """Choose the versions that may be deleted: the eligible ones that no version that stays reads, directly or not.

    :param inputs: The input of every version of a book, or None for a base version, which has none.
    :type inputs: Mapping[PageVersionId, PageVersionId | None]
    :param eligible: The versions that may go, which are not base versions and, for a preview, are old enough.
    :type eligible: Collection[PageVersionId]
    :param heads: The versions that are the current version of a stage of a page, which stay.
    :type heads: Collection[PageVersionId]
    :returns: The versions that may be deleted together, none of which is read by a version that stays.
    :rtype: set[PageVersionId]
    """
    may_go = set(eligible)
    stays = [version_id for version_id in inputs if version_id not in may_go]
    stays.extend(heads)
    reached: set[PageVersionId] = set()
    while stays:
        if (version_id := stays.pop()) in reached:
            continue
        reached.add(version_id)
        if (input_id := inputs.get(version_id)) is not None:
            stays.append(input_id)
    return may_go - reached


def readers_first(versions: Sequence[PageVersion]) -> list[list[PageVersion]]:
    """Group versions by how many of them they read, the most first, so every group is read by none of the later ones.

    A version that reads another of the set stands in a group before it, so deleting the groups in this order never
    deletes an input before the version that reads it, and the versions of one group read none of each other.

    :param versions: The versions to order, in any order.
    :type versions: Sequence[PageVersion]
    :returns: The groups from the versions that read the most of the others down to those that read none, each group in
              the order the versions came in.
    :rtype: list[list[PageVersion]]
    """
    members = {version.id: version for version in versions}
    depths: dict[PageVersionId, int] = {}
    for version in versions:
        unresolved: list[PageVersion] = []
        cursor: PageVersion | None = version
        while cursor is not None and cursor.id not in depths:
            unresolved.append(cursor)
            cursor = None if cursor.input_id is None else members.get(cursor.input_id)
        first = 0 if cursor is None else depths[cursor.id] + 1
        for offset, member in enumerate(reversed(unresolved)):
            depths[member.id] = first + offset
    groups: defaultdict[int, list[PageVersion]] = defaultdict(list)
    for version in versions:
        groups[depths[version.id]].append(version)
    return [groups[depth] for depth in sorted(groups, reverse=True)]


@frozen
class StepVersions:
    """The versions one step of a stage made on a page, and the versions that read them.

    A version names the step whose run last made it or found it made, and the processor of the type the step had then.
    The versions of a step are the ones of its present type, since a step keeps its identifier when its type is
    replaced and the results of an earlier type stay with what the page keeps for that type. A step that was cleared
    takes its versions and
    every version that read one of them, directly or through a chain, whatever stage that is, since a version left
    without its input would look like a base version of the page.

    :ivar stage: The stage of the step.
    :ivar versions: Every version of the page, of every stage, by identifier.
    :ivar made: The versions of the step.
    :ivar doomed: The versions of the step and every version that read one of them.
    """

    stage: Stage
    versions: Mapping[PageVersionId, PageVersion]
    made: frozenset[PageVersionId]
    doomed: frozenset[PageVersionId]

    @classmethod
    def of(cls, versions: Sequence[PageVersion], stage: Stage, step: Step) -> Self:
        """Find the versions of a step of its present type among the versions of a page.

        :param versions: Every version of the page, of every stage.
        :type versions: Sequence[PageVersion]
        :param stage: The stage of the step.
        :type stage: Stage
        :param step: The step, as the recipes hold it.
        :type step: Step
        :returns: The versions of the step and the ones that go with them.
        :rtype: Self
        """
        made = frozenset(
            version.id
            for version in versions
            if version.stage is stage
            and version.step_id == step.step_id
            and version.processor.key == step.processor_key
        )

        readers: defaultdict[PageVersionId, list[PageVersionId]] = defaultdict(list)
        for version in versions:
            if version.input_id is not None:
                readers[version.input_id].append(version.id)

        doomed = set(made)
        waiting = deque(made)
        while waiting:
            for reader_id in readers[waiting.popleft()]:
                if reader_id not in doomed:
                    doomed.add(reader_id)
                    waiting.append(reader_id)

        return cls(
            stage=stage,
            versions={version.id: version for version in versions},
            made=made,
            doomed=frozenset(doomed),
        )

    def depth_of(self, version_id: PageVersionId) -> int:
        """Count the versions of the stage of the step that a version reads, directly or through the chain.

        A run makes one version for each step that is on, so the count is the place the step that made the version had
        among them when it ran.

        :param version_id: The version, one of the page.
        :type version_id: PageVersionId
        :returns: The count, from zero.
        :rtype: int
        """
        depth = 0
        cursor = self.versions.get(version_id)
        while cursor is not None and cursor.input_id is not None:
            cursor = self.versions.get(cursor.input_id)
            if cursor is None or cursor.stage is not self.stage:
                break
            depth += 1
        return depth

    def input_of(self, head_id: PageVersionId) -> PageVersionId | None:
        """Give the version a page stands on once the step is cleared, which is the first one of its chain that stays.

        A run takes a version over from another step that made the same work, so the step can name several versions of
        one chain, and the one the latest of them read is deleted as well.

        :param head_id: The current version of the stage, which is one of the doomed versions.
        :type head_id: PageVersionId
        :returns: The latest version of the chain of the head the clear does not delete, or None when that is a version
                  of an earlier stage, which the first step of a recipe reads, or when the head is not deleted.
        :rtype: PageVersionId | None
        """
        cursor = self.versions.get(head_id) if head_id in self.doomed else None
        while cursor is not None and cursor.id in self.doomed:
            cursor = None if cursor.input_id is None else self.versions.get(cursor.input_id)

        return cursor.id if cursor is not None and cursor.stage is self.stage else None
