"""Tests for the settings of a test, which read nothing of the machine they run on."""

from typing import TYPE_CHECKING

from delayed_assert import assert_expectations, expect

from tests.harness.fixtures.settings import IsolatedSettings

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

CATALOGUE_VARIABLE: str = 'BOOKREVIVER_CATALOGUE_URL'
ENABLED_VARIABLE: str = 'BOOKREVIVER_TRACING__ENABLED'
EXPORT_PATH_VARIABLE: str = 'BOOKREVIVER_TRACING__EXPORT_PATH'
TRUE_VALUE: str = 'true'
# The file of the environment the settings of the application read from the working directory
DOTENV_NAME: str = '.env'
# A catalogue and a file of spans of the machine, outside the data directory of the test
MACHINE_DIR_NAME: str = 'machine'
MACHINE_CATALOGUE_NAME: str = 'catalogue.db'
MACHINE_SPANS_NAME: str = 'spans.jsonl'
# The fixture whose settings the tests read, asked for after the machine is set up
SETTINGS_FIXTURE: str = 'fx_settings'


class TestIsolatedSettings:
    """Tests for ``IsolatedSettings``, which ``fx_settings`` builds."""

    def test_the_environment_of_the_machine_does_not_reach_the_catalogue_or_the_tracing(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
    ) -> None:
        """Verify a catalogue and a file of spans named by the environment stay out of the settings of a test.

        :param tmp_path: Temporary directory of the test, holding its data directory and the files of the machine.
        :type tmp_path: Path
        :param monkeypatch: Sets the variables of the machine.
        :type monkeypatch: pytest.MonkeyPatch
        :param request: Builds the settings of the test once the variables are set.
        :type request: pytest.FixtureRequest
        """
        machine = tmp_path / MACHINE_DIR_NAME
        monkeypatch.setenv(CATALOGUE_VARIABLE, f'sqlite:///{machine / MACHINE_CATALOGUE_NAME}')
        monkeypatch.setenv(ENABLED_VARIABLE, TRUE_VALUE)
        monkeypatch.setenv(EXPORT_PATH_VARIABLE, str(machine / MACHINE_SPANS_NAME))

        settings = request.getfixturevalue(SETTINGS_FIXTURE)
        assert isinstance(settings, IsolatedSettings)

        expect(settings.resolved_catalogue_url.startswith(f'sqlite:///{settings.data_dir.resolve()}'))
        expect(not settings.tracing.enabled)
        expect(settings.tracing.export_path is None)
        assert_expectations()

    def test_the_dotenv_of_the_working_directory_does_not_reach_the_catalogue(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
    ) -> None:
        """Verify a catalogue named by the ``.env`` of the working directory stays out of the settings of a test.

        :param tmp_path: Temporary directory of the test, holding its data directory and the files of the machine.
        :type tmp_path: Path
        :param monkeypatch: Moves the working directory to the one of the machine.
        :type monkeypatch: pytest.MonkeyPatch
        :param request: Builds the settings of the test once the file is written.
        :type request: pytest.FixtureRequest
        """
        machine = tmp_path / MACHINE_DIR_NAME
        machine.mkdir()
        (machine / DOTENV_NAME).write_text(f'{CATALOGUE_VARIABLE}=sqlite:///{machine / MACHINE_CATALOGUE_NAME}\n')
        monkeypatch.chdir(machine)

        settings = request.getfixturevalue(SETTINGS_FIXTURE)
        assert isinstance(settings, IsolatedSettings)

        assert settings.resolved_catalogue_url.startswith(f'sqlite:///{settings.data_dir.resolve()}')
