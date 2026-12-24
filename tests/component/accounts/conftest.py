"""Fixtures of the account tests: the mail of the log, recorded hashing, and a signed-out browser that passes CSRF."""

from typing import TYPE_CHECKING

import pytest

from bookreviver.api.auth import signed_in_user
from tests.harness.http.accounts import (
    CSRF_COOKIE,
    CSRF_HEADER,
    ME_PATH,
    HashCalls,
    MailLog,
    RecordingPasswordHelperProvider,
    Visitor,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

    import httpx
    from dishka import Provider
    from fastapi import FastAPI


@pytest.fixture
def fx_mail(caplog: pytest.LogCaptureFixture) -> MailLog:
    """Read the messages the log mailer of the application writes during one test.

    :param caplog: The log capture of the test.
    :type caplog: pytest.LogCaptureFixture
    :returns: The mail of the log, with nothing written yet.
    :rtype: MailLog
    """
    return MailLog(caplog)


@pytest.fixture
def fx_hash_calls() -> HashCalls:
    """Build the record of the password helper calls of one test.

    :returns: An empty record, which the application's password helper writes into.
    :rtype: HashCalls
    """
    return HashCalls()


@pytest.fixture
def fx_extra_providers(fx_hash_calls: HashCalls) -> Sequence[Provider]:
    """Replace the application's password helper with one that records its calls.

    :param fx_hash_calls: Record the password helper writes the thread of each hash and check into.
    :type fx_hash_calls: HashCalls
    :returns: The provider that supplies the recording password helper.
    :rtype: Sequence[Provider]
    """
    return (RecordingPasswordHelperProvider(fx_hash_calls),)


@pytest.fixture
async def fx_browser(fx_app: FastAPI, fx_client: httpx.AsyncClient) -> httpx.AsyncClient:
    """Return a client that is signed out and sends the CSRF header, as the web interface does.

    The suite's application signs in a fixed user; putting fastapi-users' own dependency back leaves the decision to it.

    :param fx_app: The running application, whose fixed-user override is replaced.
    :type fx_app: FastAPI
    :param fx_client: In-process client of that application.
    :type fx_client: httpx.AsyncClient
    :returns: The client, holding the CSRF cookie and sending its value in the header.
    :rtype: httpx.AsyncClient
    """
    fx_app.dependency_overrides[signed_in_user] = fx_app.state.current_user
    # Any response hands out the CSRF cookie, whose value the client then echoes in the header
    await fx_client.get(ME_PATH)
    fx_client.headers[CSRF_HEADER] = fx_client.cookies[CSRF_COOKIE]
    return fx_client


@pytest.fixture
def fx_visitor(fx_browser: httpx.AsyncClient, fx_mail: MailLog) -> Visitor:
    """Build a visitor driving the account routes through the browser.

    :param fx_browser: Signed-out client that passes the CSRF check.
    :type fx_browser: httpx.AsyncClient
    :param fx_mail: Mail the visitor reads tokens from.
    :type fx_mail: MailLog
    :returns: The visitor.
    :rtype: Visitor
    """
    return Visitor(fx_browser, fx_mail)
