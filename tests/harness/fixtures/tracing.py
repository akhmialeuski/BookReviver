"""The real tracer of a test that reads what its code measured, and the watch of the spans it starts."""

from typing import TYPE_CHECKING

import pytest

from tests.harness.adapters.tracers import SPAN_FILE_NAME, SpanFile, SpanStarts

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path


@pytest.fixture
def fx_span_file(tmp_path: Path) -> Iterator[SpanFile]:
    """Start the OpenTelemetry tracer of the test, writing into a file of the test's directory.

    :param tmp_path: Temporary directory of the test, which holds the file of spans.
    :type tmp_path: Path
    :returns: Iterator yielding the tracer with its file, and closing the tracer when the test ends.
    :rtype: Iterator[SpanFile]
    """
    span_file = SpanFile(tmp_path / SPAN_FILE_NAME)
    yield span_file
    span_file.close()


@pytest.fixture
def fx_span_starts(fx_span_file: SpanFile) -> Iterator[SpanStarts]:
    """Watch the spans the tracer of the test starts.

    :param fx_span_file: The tracer of the test with its file.
    :type fx_span_file: SpanFile
    :returns: Iterator yielding the watch, and giving the tracer its own ``start`` back when the test ends.
    :rtype: Iterator[SpanStarts]
    """
    starts = SpanStarts(fx_span_file.tracer)
    yield starts
    starts.close()
