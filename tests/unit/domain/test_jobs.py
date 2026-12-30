"""Tests for the jobs of a book: their states, their work and their progress."""

import pytest
from delayed_assert import assert_expectations, expect

from bookreviver.domain.errors import InvalidParametersError
from bookreviver.domain.jobs import JobKind, JobState, ModelInstall, Progress, StageRun, TileCut
from bookreviver.domain.stages import Stage
from tests.harness.builders.domain import make_job

READER_KEY: str = 'recognition.tesseract'
MODEL: str = 'orus'


class TestJobState:
    """Tests for JobState.is_final and JobState.active()."""

    def test_only_finished_states_are_final(self) -> None:
        """Verify exactly the succeeded, failed and cancelled states are final."""
        assert {state for state in JobState if state.is_final} == {
            JobState.SUCCEEDED,
            JobState.FAILED,
            JobState.CANCELLED,
        }

    def test_active_states_are_queued_and_running(self) -> None:
        """Verify the active states are exactly the queued and running ones, the complement of the final states."""
        assert JobState.active() == {JobState.QUEUED, JobState.RUNNING}


class TestJobStage:
    """Tests for Job.stage."""

    def test_a_run_stage_job_names_the_stage_of_its_work(self) -> None:
        """Verify the stage comes out of what the job was asked to do."""
        job = make_job(kind=JobKind.RUN_STAGE, work=StageRun(stage=Stage.CLEANUP))
        assert job.stage is Stage.CLEANUP

    def test_a_job_of_another_kind_has_no_stage(self) -> None:
        """Verify an import job has no stage, whatever it was asked to do."""
        job = make_job(work=StageRun(stage=Stage.CLEANUP))
        assert job.stage is None

    def test_a_run_stage_job_with_no_work_has_no_stage(self) -> None:
        """Verify a job that was asked for nothing gives no stage and no error."""
        job = make_job(kind=JobKind.RUN_STAGE)
        assert job.stage is None


class TestJobModel:
    """Tests for Job.model."""

    def test_an_install_job_names_the_model_it_installs(self) -> None:
        """Verify the model comes out of what an install job was asked to do, and other jobs name none."""
        install = make_job(kind=JobKind.INSTALL_MODEL, work=ModelInstall(processor_key=READER_KEY, model=MODEL))

        expect(install.model == MODEL)
        expect(make_job(kind=JobKind.RUN_STAGE, work=StageRun(stage=Stage.CLEANUP)).model is None)
        assert_expectations()


class TestJobAsked:
    """Tests for Job.asked."""

    def test_the_work_is_given_as_the_value_the_worker_expects(self) -> None:
        """Verify a worker reads what its job was asked to do as the value of its kind."""
        run = StageRun(stage=Stage.CLEANUP)
        assert make_job(kind=JobKind.RUN_STAGE, work=run).asked(StageRun) is run

    def test_a_job_with_no_work_or_the_work_of_another_kind_is_refused(self) -> None:
        """Verify a worker is refused a job that was put with nothing to do, or with what another kind does."""
        with pytest.raises(InvalidParametersError):
            make_job(kind=JobKind.RUN_STAGE).asked(StageRun)
        with pytest.raises(InvalidParametersError):
            make_job(kind=JobKind.CUT_TILES, work=StageRun(stage=Stage.CLEANUP)).asked(TileCut)


class TestProgress:
    """Tests for Progress.fraction."""

    @pytest.mark.parametrize(('done', 'total', 'fraction'), [(0, 0, 0.0), (1, 4, 0.25), (4, 4, 1.0)])
    def test_fraction(self, done: int, total: int, fraction: float) -> None:
        """Verify the fraction is done over total, and zero while the total is unknown.

        :param done: Steps completed.
        :type done: int
        :param total: Steps in all, zero while unknown.
        :type total: int
        :param fraction: Fraction the progress must report.
        :type fraction: float
        """
        assert Progress(done=done, total=total).fraction == fraction
