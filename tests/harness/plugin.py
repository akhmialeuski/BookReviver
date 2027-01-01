"""The pytest plugin of the suite, which marks every test with the level of its directory and holds it to that level.

The levels are the directories right under ``tests``, so ``-m unit`` selects the unit tests and nothing else. A test
anywhere else has no level, so its collection stops the run instead of leaving it unmarked. A test that takes a fixture
its level refuses, such as a unit test taking ``tmp_path``, fails at setup before any fixture runs. The plugin sees only
fixtures, so a test that opens a file or starts a process by itself is left to review. A unit test runs with no opener
of the parts of a book, so a real ``Book`` built there fails instead of opening the database an earlier integration test
of the same worker registered. A test marked ``timing`` asserts a time limit, so a worker of a parallel run skips it and
a run in one process runs it. It also loads the fixtures that tests of several levels share, and pytester for its own
tests.
"""

from collections.abc import Generator
from typing import TYPE_CHECKING

import pytest
import xdist

from bookreviver.domain.labels import LabeledStrEnum
from bookreviver.ports import book_parts

if TYPE_CHECKING:
    from collections.abc import Mapping

pytest_plugins = (
    'pytester',
    'tests.harness.fixtures.anyio_backend',
    'tests.harness.fixtures.settings',
    'tests.harness.fixtures.databases',
    'tests.harness.fixtures.books',
    'tests.harness.fixtures.jobs',
    'tests.harness.fixtures.tracing',
)

# The directory under the root of the project that holds one directory per level
TESTS_DIR: str = 'tests'
# What joins the names a message lists
NAME_SEPARATOR: str = ', '


class Level(LabeledStrEnum):
    """Level of a test, which is the name of the directory under ``tests`` that holds it."""

    UNIT = 'unit', 'runs in memory, with no file, process, clock or database'
    INTEGRATION = (
        'integration',
        'uses one real technology in the process, such as SQLite files or a temporary directory',
    )
    CONTRACT = 'contract', 'runs the suite of one port on every adapter and on its fake, if it has one'
    COMPONENT = 'component', 'runs the whole backend in the process through an HTTP client'


# The fixtures that run the application, which only a component test may take
APP_FIXTURES: frozenset[str] = frozenset({'fx_app', 'fx_client'})
# The fixtures each level refuses: the disk, the SQLite files built on it and the application. A fixture taken
# through another one counts, since pytest lists the whole closure of a test
REFUSED_FIXTURES: Mapping[Level, frozenset[str]] = {
    Level.UNIT: frozenset(
        {'tmp_path', 'tmp_path_factory', 'fx_schema_template', 'fx_book_template', 'fx_database', 'fx_books'}
    )
    | APP_FIXTURES,
    Level.INTEGRATION: APP_FIXTURES,
}
LEVEL_KEY: pytest.StashKey[Level] = pytest.StashKey[Level]()
# The marker of a test that asserts a time limit, and why a parallel run skips it
TIMING: str = 'timing'
TIMING_LINE: str = (
    f'{TIMING}: asserts a time limit, which a machine busy with every core holds only by chance, so a parallel run '
    'skips it and `pytest -n 0 -m timing` runs it alone'
)
TIMING_SKIP: str = 'a time limit holds only on free cores, so this test runs alone: pytest -n 0 -m timing'


def pytest_configure(config: pytest.Config) -> None:
    """Register the marker of every level and the marker of a time limit, so that ``--strict-markers`` accepts them.

    :param config: Configuration of the run.
    :type config: pytest.Config
    """
    for level in Level:
        config.addinivalue_line('markers', f'{level}: {level.label}')
    config.addinivalue_line('markers', TIMING_LINE)


def pytest_collection_modifyitems(session: pytest.Session, config: pytest.Config, items: list[pytest.Item]) -> None:
    """Mark every collected test with the level of the directory under ``tests`` that holds it.

    A worker of a parallel run also skips every test that asserts a time limit, because the other workers keep every
    core busy, which is what pytest-benchmark does with its benchmarks under xdist. A run in one process runs them.

    :param session: The session of the run, which xdist tells to be one of its workers.
    :type session: pytest.Session
    :param config: Configuration of the run, whose root holds the directory of the tests.
    :type config: pytest.Config
    :param items: The collected tests.
    :type items: list[pytest.Item]
    :raises pytest.UsageError: When a test lies outside the directories of the levels.
    """
    tests_dir = config.rootpath / TESTS_DIR
    in_parallel = xdist.is_xdist_worker(session)
    for item in items:
        parts = item.path.relative_to(tests_dir).parts if item.path.is_relative_to(tests_dir) else ()
        if not parts or parts[0] not in Level:
            levels = NAME_SEPARATOR.join(Level)
            err_msg = f'{item.nodeid} lies outside the directories of the levels ({levels}) under {tests_dir}'
            raise pytest.UsageError(err_msg)
        item.stash[LEVEL_KEY] = Level(parts[0])
        # The name of a marker travels to the controller of a parallel run, which serialises a plain string only
        item.add_marker(item.stash[LEVEL_KEY].value)
        if in_parallel and item.get_closest_marker(TIMING) is not None:
            item.add_marker(pytest.mark.skip(reason=TIMING_SKIP))


@pytest.hookimpl(tryfirst=True)
def pytest_runtest_setup(item: pytest.Item) -> None:
    """Fail a test at setup, before any of its fixtures runs, when it takes a fixture that its level refuses.

    :param item: The test about to be set up.
    :type item: pytest.Item
    """
    if not isinstance(item, pytest.Function):
        return
    level = item.stash[LEVEL_KEY]
    if refused := sorted(REFUSED_FIXTURES.get(level, frozenset()) & set(item.fixturenames)):
        pytest.fail(f'tests/{level} {level.label}, but the test takes {NAME_SEPARATOR.join(refused)}', pytrace=False)


@pytest.hookimpl(wrapper=True)
def pytest_runtest_protocol(item: pytest.Item) -> Generator[None, object, object]:
    """Run a unit test with no opener of the parts of a book, from its setup to its teardown.

    The integration tests register the openers of the SQLAlchemy and file adapters for the whole worker, so a unit test
    that builds a real ``Book`` would open a database without saying so. With the openers empty it raises at once, and
    the openers come back for the tests after it. A fixture of a wider scope first set up by a unit test registers into
    the empty openers, so such a registration lasts only for that test.

    :param item: The test about to run.
    :type item: pytest.Item
    :returns: The generator pytest drives around the run of the test, which hands on the result of the run.
    :rtype: Generator[None, object, object]
    """
    if item.stash.get(LEVEL_KEY, None) is not Level.UNIT:
        return (yield)
    with pytest.MonkeyPatch.context() as patches:
        patches.setattr(book_parts, '_OPENERS', {})
        return (yield)
