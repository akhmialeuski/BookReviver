"""Tests for the mail of the account manager, sent through an autospec mock of the ``Mailer`` port."""

from typing import TYPE_CHECKING
from unittest.mock import create_autospec

import pytest
from anyio import CapacityLimiter
from fastapi_users.password import PasswordHelper
from fastapi_users.schemas import BaseUserCreate

from bookreviver.adapters.persistence.sqlalchemy.accounts import AccessTokenDatabase, AccountDatabase, AccountTable
from bookreviver.app.providers.accounts import AccountMail, PasswordHasher, UserManager
from bookreviver.app.settings import AuthSettings, Settings
from bookreviver.ports.runtime import Mailer
from tests.harness.fixtures.settings import TEST_SECRET
from tests.harness.http.accounts import PASSWORD

if TYPE_CHECKING:
    from unittest.mock import Mock

pytestmark = pytest.mark.anyio

EMAIL: str = 'reader@example.com'
TOKEN: str = 'token-of-the-link'
# Settings built without reading the environment or a file, so the machine of a developer changes nothing
SETTINGS: Settings = Settings.model_construct(auth=AuthSettings(secret=TEST_SECRET))


def _manager(mailer: Mock) -> UserManager:
    """Build the manager over mocks of its databases, mailing through ``mailer``.

    :param mailer: Autospec mock of the mail port.
    :type mailer: Mock
    :returns: The manager.
    :rtype: UserManager
    """
    return UserManager(
        create_autospec(AccountDatabase, instance=True),
        hasher=PasswordHasher(PasswordHelper(), limiter=CapacityLimiter(1)),
        mailer=mailer,
        tokens=create_autospec(AccessTokenDatabase, instance=True),
        settings=SETTINGS,
    )


class TestMailOfTheLinks:
    """Tests for the messages that carry a link with a token."""

    @pytest.mark.parametrize(
        ('hook', 'mail'),
        [('on_after_request_verify', AccountMail.VERIFY), ('on_after_forgot_password', AccountMail.RESET)],
        ids=['verify', 'reset'],
    )
    async def test_the_message_links_the_page_of_the_mail_with_the_token(self, hook: str, mail: AccountMail) -> None:
        """Verify the hook sends one message to the account, built by its kind of mail with the token in the link.

        The port is an autospec mock, so a call of ``send`` with other arguments than the port declares fails here.

        :param hook: Name of the hook of fastapi-users that mails the link.
        :type hook: str
        :param mail: Kind of mail the hook sends.
        :type mail: AccountMail
        """
        mailer = create_autospec(Mailer, spec_set=True, instance=True)

        await getattr(_manager(mailer), hook)(AccountTable(email=EMAIL), TOKEN)

        mailer.send.assert_awaited_once_with(mail.to(EMAIL, public_url=SETTINGS.public_url, token=TOKEN))


class TestMailOfATakenAddress:
    """Tests for the message a registration of a taken address sends."""

    async def test_the_owner_is_told_that_the_account_exists(self) -> None:
        """Verify registering a taken address sends its owner the one message that says so, with no token."""
        mailer = create_autospec(Mailer, spec_set=True, instance=True)

        # The mock of the database answers every address with an account, so the address is taken
        await _manager(mailer).create(BaseUserCreate(email=EMAIL, password=PASSWORD))

        mailer.send.assert_awaited_once_with(AccountMail.ALREADY_REGISTERED.to(EMAIL, public_url=SETTINGS.public_url))
