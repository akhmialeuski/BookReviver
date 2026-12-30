"""Settings of a test with a fresh data directory, its storage root, and the account the tests act as."""

from typing import TYPE_CHECKING, override

import pytest

from bookreviver.app.settings import AuthSettings, Settings
from bookreviver.domain.accounts import Actor
from tests.harness.builders.domain import new_account_id

if TYPE_CHECKING:
    from pathlib import Path

    from pydantic_settings import BaseSettings, PydanticBaseSettingsSource


TEST_SECRET: str = 'test-secret-that-is-long-enough-for-signing'


class IsolatedSettings(Settings):
    """The settings of a test, read from what the test passes and from nothing on the machine."""

    @classmethod
    @override
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        """Read the settings from the arguments of the test alone, so no variable and no file of the machine reaches it.

        :param settings_cls: The class of the settings being built.
        :type settings_cls: type[BaseSettings]
        :param init_settings: The values the test passes, the one source kept.
        :type init_settings: PydanticBaseSettingsSource
        :param env_settings: The ``BOOKREVIVER_*`` variables of the environment, which are left out.
        :type env_settings: PydanticBaseSettingsSource
        :param dotenv_settings: The ``.env`` file of the working directory, which is left out.
        :type dotenv_settings: PydanticBaseSettingsSource
        :param file_secret_settings: The directory of secrets, which is left out.
        :type file_secret_settings: PydanticBaseSettingsSource
        :returns: The values the test passes, with the defaults of the fields filling in the rest.
        :rtype: tuple[PydanticBaseSettingsSource, ...]
        """
        return (init_settings,)


@pytest.fixture
def fx_settings(tmp_path: Path) -> Settings:
    """Build settings with a fresh data directory, whose SQLite file the test creates from the schema template.

    :param tmp_path: Temporary directory of the test, holding the data directory.
    :type tmp_path: Path
    :returns: Settings with a test secret, cookies allowed over plain HTTP and no built frontend, read from nothing
              on the machine, so the environment and the ``.env`` of a developer never change what a test sees,
              writes or sends.
    :rtype: Settings
    """
    return IsolatedSettings(
        data_dir=tmp_path / 'data',
        frontend_dir=tmp_path / 'no-frontend',
        auth=AuthSettings(secret=TEST_SECRET, cookie_secure=False),
    )


@pytest.fixture
def fx_storage_root(fx_settings: Settings) -> Path:
    """Return the storage root of the test, which holds the directory of every book as the application's does.

    :param fx_settings: Settings of the test, which name the storage root.
    :type fx_settings: Settings
    :returns: Directory the stores, the archive and the books of the test write under, created by the first write.
    :rtype: Path
    """
    return fx_settings.storage_root


@pytest.fixture
def fx_actor() -> Actor:
    """Build the account the API tests act as.

    :returns: Actor with a fresh account identifier.
    :rtype: Actor
    """
    return Actor(account_id=new_account_id())
