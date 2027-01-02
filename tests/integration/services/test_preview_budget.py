"""Tests for the budget of a preview on the visible page, which they read from the ``job`` span of the preview.

The preview goes through the processing services as a request and a worker would take it, with the real
``geometry.deskew``, so the span of the job covers every step of the preview, the values laid over the recipe, the
processor, the version written and the files stored, which is what the report of a run measures as well.
"""

from typing import TYPE_CHECKING

import pytest
from delayed_assert import assert_expectations, expect

from bookreviver.app import trace_report
from bookreviver.domain.events import PageVersionReady
from bookreviver.domain.jobs import JobKind, StepPreview
from bookreviver.domain.recipes import Step
from bookreviver.domain.spans import SpanAttribute, SpanName, SpanParent, StepOutcome
from bookreviver.domain.stages import Stage
from bookreviver.domain.versions import VersionData, VersionScale
from tests.harness.images.samples import ANGLE_TOLERANCE, png_bytes, text_page, turned

if TYPE_CHECKING:
    from tests.harness.adapters.tracers import SpanFile
    from tests.harness.builders.domain import BookOpener
    from tests.harness.builders.processing import ProcessingKit

pytestmark = [pytest.mark.anyio, pytest.mark.timing]

DESKEW_KEY: str = 'geometry.deskew'
# The page of the preview, which is as long as a preview goes, and the angle it was turned by, in degrees
PAGE_WIDTH_PX: int = 1_400
PAGE_HEIGHT_PX: int = 2_048
SKEW_DEGREES: float = 2.0


class TestPreviewBudget:
    """Tests for the time of a preview of the visible page, read from the span of its job."""

    async def test_preview_of_the_visible_page_fits_the_budget(
        self, fx_traced_cv_kit: ProcessingKit, fx_open_book: BookOpener, fx_span_file: SpanFile
    ) -> None:
        """Verify the ``job`` span of the preview, with the deskew that ran in it, ended within the budget.

        :param fx_traced_cv_kit: The processing kit with the OpenCV plugins, whose runs are timed.
        :type fx_traced_cv_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        :param fx_span_file: The tracer of the kit with the file of its spans.
        :type fx_span_file: SpanFile
        """
        actor, book_id = await fx_traced_cv_kit.seed_book()
        page, _ = await fx_traced_cv_kit.seed_scan_page(book_id)
        scan = turned(text_page(PAGE_WIDTH_PX, PAGE_HEIGHT_PX), SKEW_DEGREES)
        await fx_traced_cv_kit.seed_base_version(book_id, page, image=png_bytes(scan))

        preview = StepPreview(
            page_id=page.id, stage=Stage.GEOMETRY, steps=(Step(processor_key=DESKEW_KEY),), step_index=0
        )
        job = await fx_traced_cv_kit.service().start_preview(fx_open_book(actor, book_id), preview, asker=actor)

        # The application opens this span around the entry point of every job in app.jobs.job_runner, which the runner
        # of the kit does not do, so it is opened here with the same name and attributes
        job_attributes = {SpanAttribute.JOB_KIND: JobKind.PREVIEW_STEP, SpanAttribute.JOB_ID: str(job.id)}
        with fx_span_file.tracer.span(SpanName.JOB, job_attributes, parent=SpanParent.NONE):
            await fx_traced_cv_kit.work_queue()

        [job_span] = fx_span_file.spans(SpanName.JOB)
        [step_span] = [
            span
            for span in fx_span_file.spans(SpanName.STEP)
            if span.attributes[SpanAttribute.STEP_TYPE] == DESKEW_KEY
            and span.attributes[SpanAttribute.STEP_SCALE] == VersionScale.PREVIEW
        ]
        [ready] = [event for event in fx_traced_cv_kit.events.published if isinstance(event, PageVersionReady)]

        expect(step_span.attributes[SpanAttribute.STEP_OUTCOME] == StepOutcome.RAN)
        # The limit is the one the report of a run checks, so the test and the report cannot drift apart
        duration_ms = job_span.duration_ms
        expect(duration_ms < trace_report.PREVIEW_BUDGET.limit_ms, f'The preview job took {duration_ms} ms.')
        # A page the step did not find the lines of would end as fast, and the budget would say nothing
        expect(abs(ready.version.data[VersionData.ANGLE] + SKEW_DEGREES) < ANGLE_TOLERANCE)
        assert_expectations()
