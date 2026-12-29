"""Tests for the probe of the event-loop lag, which records one ``loop.lag`` span for each tick it sleeps.

The probe runs in a task group of the test, over a mock of the tracer port that sets an event when a tick has started.
A tick starts as the one before it ends, so the next tick starting means the one before it has its lag. The only
deliberate delay is one blocking ``time.sleep``, which stalls the loop while the probe is asleep.
"""

import time
from unittest.mock import NonCallableMagicMock, call, create_autospec

import anyio
import pytest
from delayed_assert import assert_expectations, expect

from bookreviver.app.tracing import LoopLagProbe
from bookreviver.domain.spans import SpanAttribute, SpanName, SpanParent
from bookreviver.ports.tracing import StartedSpan, Tracer

pytestmark = pytest.mark.anyio

INTERVAL_SECONDS: float = 0.01
# Ten intervals, so the tick that sleeps through the block ends about 90 ms late
BLOCKED_SECONDS: float = 0.1
# Below the 90 ms of the block, so that a coarse timer does not fail the test
LATE_TICK_MS: float = 80.0


def block_the_loop(seconds: float) -> None:
    """Stall the event loop for ``seconds`` the way a synchronous call in a handler does.

    :param seconds: How long nothing else on the loop runs.
    :type seconds: float
    """
    time.sleep(seconds)


class TickTracer:
    """A mock of the tracer port that hands out a mock span for each tick and tells the test when a tick has started.

    :ivar tracer: The mock, whose ``start`` returns a new mock span each time.
    :ivar spans: The spans handed out, in the order the ticks started.
    """

    def __init__(self) -> None:
        """Start with no tick started and none awaited."""
        self.tracer = create_autospec(Tracer, spec_set=True, instance=True)
        self.tracer.start.side_effect = self._start
        self.spans: list[NonCallableMagicMock] = []
        self._started = anyio.Event()

    def next_tick(self) -> anyio.Event:
        """Await the next tick that starts from now on.

        :returns: Event that is set when it has started.
        :rtype: anyio.Event
        """
        self._started = anyio.Event()
        return self._started

    def lags(self) -> list[float]:
        """Read the lag every tick that ended set on its span.

        :returns: The lags in milliseconds, in the order of the ticks.
        :rtype: list[float]
        """
        return [
            float(value)
            for span in self.spans
            for key, value in (attribute.args for attribute in span.set_attribute.call_args_list)
            if key is SpanAttribute.LAG_MS
        ]

    def _start(self, *_args: object, **_kwargs: object) -> NonCallableMagicMock:
        """Hand out a mock span for the tick that starts, and set the awaited event.

        :param _args: What the probe passed, which ``call_args_list`` of ``start`` keeps.
        :type _args: object
        :param _kwargs: The keywords the probe passed.
        :type _kwargs: object
        :returns: The mock span of the tick.
        :rtype: NonCallableMagicMock
        """
        self.spans.append(create_autospec(StartedSpan, spec_set=True, instance=True))
        self._started.set()
        return self.spans[-1]


class TestLoopLagProbe:
    """Tests for the ticks of the probe."""

    async def test_blocked_loop_is_recorded_as_the_lag_of_the_tick_it_delayed(self) -> None:
        """Verify a tick asleep while the loop is blocked ends late by about the block, and its span is a root.

        The probe is known to be asleep once its first tick has started. The second wait is set before the block, so
        the tick that starts after the block is the one that follows the late one, which has ended and holds its lag.
        Every tick asks for a span with no parent, so it belongs to no request that happens to be current.
        """
        ticks = TickTracer()
        probe = LoopLagProbe(tracer=ticks.tracer, interval_seconds=INTERVAL_SECONDS)
        asleep = ticks.next_tick()

        async with anyio.create_task_group() as group:
            group.start_soon(probe.run)
            await asleep.wait()
            resumed = ticks.next_tick()
            block_the_loop(BLOCKED_SECONDS)
            await resumed.wait()
            group.cancel_scope.cancel()

        lags = ticks.lags()
        expect(bool(lags), 'No tick was recorded.')
        expect(max(lags, default=0.0) >= LATE_TICK_MS, f'The lags were {lags}.')
        expect(all(lag >= 0.0 for lag in lags))

        expect(
            all(start == call(SpanName.LOOP_LAG, parent=SpanParent.NONE) for start in ticks.tracer.start.call_args_list)
        )
        expect(all(span.end.call_count == 1 for span in ticks.spans[:-1]))
        assert_expectations()
