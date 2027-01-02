"""Tests for the rules over the chains of versions a page keeps."""

from typing import TYPE_CHECKING
from uuid import uuid4

from attrs import evolve
from delayed_assert import assert_expectations, expect

from bookreviver.domain.ids import PageId, PageVersionId
from bookreviver.domain.recipes import Step
from bookreviver.domain.stages import Stage
from bookreviver.domain.version_chains import StepVersions, readers_first
from bookreviver.domain.versions import ProcessorRef
from tests.harness.builders.domain import make_page_version

if TYPE_CHECKING:
    from bookreviver.domain.versions import PageVersion

DESKEW_KEY: str = 'geometry.deskew'
CROP_KEY: str = 'geometry.crop'
NORMALIZE_KEY: str = 'geometry.normalize'
DESKEW: Step = Step(processor_key=DESKEW_KEY)
CROP: Step = Step(processor_key=CROP_KEY)
NORMALIZE: Step = Step(processor_key=NORMALIZE_KEY)
CLEANUP: Step = Step(processor_key='cleanup.binarize')
UNKNOWN_VERSION: PageVersionId = PageVersionId('0000000000000000')


def made_by(page_id: PageId, step: Step, stage: Stage, minutes: int, read: PageVersion | None) -> PageVersion:
    """Build a version a step made, reading another version.

    :param page_id: Page the version belongs to.
    :type page_id: PageId
    :param step: The step whose run made it, with the processor it runs.
    :type step: Step
    :param stage: Stage of the version.
    :type stage: Stage
    :param minutes: Minutes after the epoch the version was created.
    :type minutes: int
    :param read: The version it reads, or None.
    :type read: PageVersion | None
    :returns: The version.
    :rtype: PageVersion
    """
    return evolve(
        make_page_version(page_id=page_id, minutes=minutes),
        stage=stage,
        processor=ProcessorRef(key=step.processor_key, version='1'),
        step_id=step.step_id,
        input_id=None if read is None else read.id,
    )


class TestReadersFirst:
    """Tests for readers_first."""

    def test_a_reader_stands_in_a_group_before_the_version_it_reads(self) -> None:
        """Verify the groups go from the version that reads the most down to the one that reads none."""
        page_id = PageId(uuid4())
        base = make_page_version(page_id=page_id)
        first = evolve(make_page_version(page_id=page_id, minutes=1), input_id=base.id)
        second = evolve(make_page_version(page_id=page_id, minutes=2), input_id=first.id)
        sibling = evolve(make_page_version(page_id=page_id, minutes=3), input_id=base.id)
        groups = readers_first([base, sibling, first, second])
        assert [[version.id for version in group] for group in groups] == [
            [second.id],
            [sibling.id, first.id],
            [base.id],
        ]

    def test_an_input_outside_the_set_does_not_count(self) -> None:
        """Verify a version whose input is not among the versions stands with those that read none of them."""
        page_id = PageId(uuid4())
        kept = make_page_version(page_id=page_id)
        reader = evolve(make_page_version(page_id=page_id, minutes=1), input_id=kept.id)
        assert [[version.id for version in group] for group in readers_first([reader])] == [[reader.id]]

    def test_no_versions_make_no_group(self) -> None:
        """Verify an empty set gives no group."""
        assert readers_first([]) == []


class TestStepVersions:
    """Tests for StepVersions."""

    @staticmethod
    def book() -> list[PageVersion]:
        """Build the versions of a page: a base, a chain of three steps, a second run of the middle one, and a cleanup.

        :returns: The base, deskew, crop, normalize, cleanup and the second crop, in that order.
        :rtype: list[PageVersion]
        """
        page_id = PageId(uuid4())
        base = make_page_version(page_id=page_id)

        deskew = made_by(page_id, DESKEW, Stage.GEOMETRY, 1, base)
        crop = made_by(page_id, CROP, Stage.GEOMETRY, 2, deskew)
        normalize = made_by(page_id, NORMALIZE, Stage.GEOMETRY, 3, crop)
        cleanup = made_by(page_id, CLEANUP, Stage.CLEANUP, 4, normalize)
        again = made_by(page_id, CROP, Stage.GEOMETRY, 5, deskew)

        return [base, deskew, crop, normalize, cleanup, again]

    def test_a_step_has_the_versions_that_name_it_and_those_that_read_them_go_with_them(self) -> None:
        """Verify both runs of the middle step are its versions, and the later versions of every stage go with them."""
        versions = self.book()
        _, _, crop, normalize, cleanup, again = versions
        chain = StepVersions.of(versions, Stage.GEOMETRY, CROP)
        expect(chain.made == {crop.id, again.id})
        expect(chain.doomed == {crop.id, again.id, normalize.id, cleanup.id})
        assert_expectations()

    def test_a_version_of_the_same_processor_that_names_another_step_is_not_the_step(self) -> None:
        """Verify a step does not take the version another step of its processor made, whatever place either had."""
        versions = self.book()
        _, deskew, crop, _, _, _ = versions
        other = made_by(crop.page_id, Step(processor_key=CROP_KEY), Stage.GEOMETRY, 6, deskew)

        chain = StepVersions.of([*versions, other], Stage.GEOMETRY, CROP)

        expect(other.id not in chain.made)
        expect(other.id not in chain.doomed)
        assert_expectations()

    def test_a_version_the_step_made_under_an_earlier_type_is_not_the_step(self) -> None:
        """Verify a step whose type was replaced keeps out what it made with the processor of its earlier type."""
        versions = self.book()
        _, deskew, crop, _, _, _ = versions
        retyped = evolve(CROP, processor_key=NORMALIZE_KEY)
        made = made_by(crop.page_id, retyped, Stage.GEOMETRY, 6, deskew)

        chain = StepVersions.of([*versions, made], Stage.GEOMETRY, retyped)

        expect(chain.made == {made.id})
        expect(crop.id not in chain.doomed)
        assert_expectations()

    def test_a_version_that_names_no_step_belongs_to_none(self) -> None:
        """Verify a version made before the versions named their step is no step's, so a clear leaves it."""
        versions = [evolve(version, step_id=None) for version in self.book()]
        chain = StepVersions.of(versions, Stage.GEOMETRY, CROP)
        expect(chain.made == frozenset())
        expect(chain.doomed == frozenset())
        assert_expectations()

    def test_the_page_stands_on_what_the_step_read_in_its_own_chain(self) -> None:
        """Verify the version a head goes back to is the input of the version of the step in the chain of the head."""
        versions = self.book()
        _, deskew, crop, normalize, _, again = versions
        chain = StepVersions.of(versions, Stage.GEOMETRY, CROP)

        expect(chain.input_of(normalize.id) == deskew.id)
        expect(chain.input_of(crop.id) == deskew.id)
        expect(chain.input_of(again.id) == deskew.id)
        assert_expectations()

    def test_a_step_named_twice_in_one_chain_leaves_the_page_on_what_its_earliest_version_read(self) -> None:
        """Verify the page stands on no version the clear deletes when the step took a version over from another."""
        page_id = PageId(uuid4())
        base = make_page_version(page_id=page_id)
        taken = made_by(page_id, CROP, Stage.GEOMETRY, 1, base)
        crop = made_by(page_id, CROP, Stage.GEOMETRY, 2, taken)
        normalize = made_by(page_id, NORMALIZE, Stage.GEOMETRY, 3, crop)

        chain = StepVersions.of([base, taken, crop, normalize], Stage.GEOMETRY, CROP)

        expect(chain.input_of(normalize.id) is None)
        assert_expectations()

    def test_the_page_stands_on_the_latest_version_of_its_chain_the_step_did_not_make(self) -> None:
        """Verify a chain with the versions of the step after a version of another step goes back to that version."""
        page_id = PageId(uuid4())
        base = make_page_version(page_id=page_id)
        deskew = made_by(page_id, DESKEW, Stage.GEOMETRY, 1, base)
        taken = made_by(page_id, CROP, Stage.GEOMETRY, 2, deskew)
        crop = made_by(page_id, CROP, Stage.GEOMETRY, 3, taken)
        normalize = made_by(page_id, NORMALIZE, Stage.GEOMETRY, 4, crop)

        chain = StepVersions.of([base, deskew, taken, crop, normalize], Stage.GEOMETRY, CROP)

        expect(chain.input_of(normalize.id) == deskew.id)
        assert_expectations()

    def test_the_first_step_leaves_the_page_standing_on_nothing_of_its_stage(self) -> None:
        """Verify what the first step read, which an earlier stage made, is no current version of the stage."""
        versions = self.book()
        _, deskew, crop, normalize, cleanup, again = versions
        chain = StepVersions.of(versions, Stage.GEOMETRY, DESKEW)
        expect(chain.doomed == {deskew.id, crop.id, normalize.id, cleanup.id, again.id})
        expect(chain.input_of(normalize.id) is None)
        assert_expectations()

    def test_a_head_that_the_step_did_not_make_has_no_input_to_stand_on(self) -> None:
        """Verify a version outside the chains of the step, and a version that is not listed, give none."""
        versions = self.book()
        chain = StepVersions.of(versions, Stage.GEOMETRY, NORMALIZE)
        expect(chain.input_of(versions[1].id) is None)
        expect(chain.input_of(UNKNOWN_VERSION) is None)
        assert_expectations()

    def test_the_depth_of_a_version_counts_the_versions_of_its_stage_it_reads(self) -> None:
        """Verify the first step of the stage has depth zero, a later one counts its chain, and an unknown one zero."""
        versions = self.book()
        _, deskew, crop, normalize, _, _ = versions
        chain = StepVersions.of(versions, Stage.GEOMETRY, CROP)
        expect([chain.depth_of(version.id) for version in (deskew, crop, normalize)] == [0, 1, 2])
        expect(chain.depth_of(UNKNOWN_VERSION) == 0)
        assert_expectations()

    def test_the_versions_that_go_with_the_step_do_not_depend_on_the_order_of_the_list(self) -> None:
        """Verify a version listed before the version it reads is doomed as well, across two stages."""
        versions = self.book()
        _, _, crop, normalize, cleanup, again = versions
        chain = StepVersions.of(versions[::-1], Stage.GEOMETRY, CROP)
        expect(chain.made == {crop.id, again.id})
        expect(chain.doomed == {crop.id, again.id, normalize.id, cleanup.id})
        assert_expectations()
