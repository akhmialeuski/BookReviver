"""Tests for registration, verification, sign-in, sign-out and password reset through the HTTP API."""

import threading
from http import HTTPStatus
from typing import TYPE_CHECKING
from uuid import uuid4

import httpx
import pytest
from delayed_assert import assert_expectations, expect
from fastapi import APIRouter
from fastapi_users.router.common import ErrorCode

from bookreviver.adapters.persistence.sqlalchemy.accounts import AccessTokenDatabase
from bookreviver.api.access import AccessDep
from bookreviver.api.schemas.accounts import AccountRead
from bookreviver.app.providers.accounts import SESSION_COOKIE, AccountMail, UserManager
from tests.harness.http.accounts import (
    CSRF_COOKIE,
    DETAIL_FIELD,
    EMAIL_FIELD,
    FORGOT_PATH,
    LOGOUT_PATH,
    ME_PATH,
    PASSWORD,
    PASSWORD_FIELD,
    RESET_PATH,
    TOKEN_PARAMETER,
    USERS_PATH,
    VERIFY_PATH,
    HashStep,
    RecordingPasswordHelper,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from fastapi import FastAPI

    from bookreviver.app.settings import Settings
    from tests.harness.http.accounts import HashCalls, MailLog, Visitor

pytestmark = pytest.mark.anyio

EMAIL: str = 'reader@example.org'
OTHER_EMAIL: str = 'stranger@example.org'
NEW_PASSWORD: str = 'a completely different phrase'
ACTOR_PATH: str = '/test/actor'
HTTPS_BASE_URL: str = 'https://testserver'


async def _status_with_session(client: httpx.AsyncClient, token: str) -> HTTPStatus:
    """Answer what ``GET /users/me`` says to a request that carries only the given session token.

    The header replaces the cookie jar of the client, which holds the token of the last sign-in. It repeats the CSRF
    cookie of the jar, since a request without it is handed a new one, and the header of the client no longer matches.

    :param client: Client of the application.
    :type client: httpx.AsyncClient
    :param token: Value of the session cookie to send.
    :type token: str
    :returns: The status of the answer.
    :rtype: HTTPStatus
    """
    cookies = f'{SESSION_COOKIE}={token}; {CSRF_COOKIE}={client.cookies[CSRF_COOKIE]}'
    response = await client.get(ME_PATH, headers={'cookie': cookies})
    return HTTPStatus(response.status_code)


def _session_cookie_header(response: httpx.Response) -> str:
    """Return the ``Set-Cookie`` header that carries the session.

    :param response: Response of a route that signs in.
    :type response: httpx.Response
    :returns: The header value that sets the session cookie.
    :rtype: str
    """
    return next(header for header in response.headers.get_list('set-cookie') if header.startswith(SESSION_COOKIE))


actor_router = APIRouter()


@actor_router.get(ACTOR_PATH)
def whoami(access: AccessDep) -> str:
    """Answer with the identifier of the acting account.

    :param access: Access that resolved the account from the request's session.
    :type access: Access
    :returns: The account identifier as text.
    :rtype: str
    """
    return str(access.actor.account_id)


@pytest.fixture
def fx_actor_route(fx_app: FastAPI) -> None:
    """Serve ``ACTOR_PATH``, answering with the account ``Access`` resolves.

    :param fx_app: The running application the route is added to.
    :type fx_app: FastAPI
    """
    fx_app.include_router(actor_router)


@pytest.fixture
async def fx_registered_visitor(fx_visitor: Visitor) -> Visitor:
    """Return the visitor after another address was registered while the fixtures of the test were set up.

    :param fx_visitor: Signed-out visitor of the application.
    :type fx_visitor: Visitor
    :returns: The same visitor, whose registration mailed a link before the body of the test starts.
    :rtype: Visitor
    """
    (await fx_visitor.register(OTHER_EMAIL)).raise_for_status()
    return fx_visitor


class TestRegister:
    """Tests for POST /auth/register."""

    async def test_the_mail_of_a_fixture_is_read_in_the_test_until_it_is_cleared(
        self, fx_registered_visitor: Visitor, fx_mail: MailLog
    ) -> None:
        """Verify the mail sent while the fixtures were set up reads in the body, before its own mail, until a clear.

        :param fx_registered_visitor: Visitor whose fixture registered another address.
        :type fx_registered_visitor: Visitor
        :param fx_mail: Mail the application wrote to the log.
        :type fx_mail: MailLog
        """
        expect([message.to for message in fx_mail.sent] == [OTHER_EMAIL])

        await fx_registered_visitor.register(EMAIL)
        expect([message.to for message in fx_mail.sent] == [OTHER_EMAIL, EMAIL])

        fx_mail.clear()
        expect(not fx_mail.sent)

        await fx_registered_visitor.register(EMAIL)
        expect([message.to for message in fx_mail.sent] == [EMAIL])
        assert_expectations()

    async def test_new_account_gets_verification_mail(self, fx_visitor: Visitor, fx_mail: MailLog) -> None:
        """Verify a registration creates an unverified account and mails a link to confirm the address.

        :param fx_visitor: Signed-out visitor of the application.
        :type fx_visitor: Visitor
        :param fx_mail: Mail the application wrote to the log.
        :type fx_mail: MailLog
        """
        response = await fx_visitor.register(EMAIL)
        account = AccountRead.model_validate(response.json())

        expect(response.status_code == HTTPStatus.CREATED)
        expect(account.email == EMAIL)
        expect(account.is_verified is False)
        expect([(message.to, message.subject) for message in fx_mail.sent] == [(EMAIL, AccountMail.VERIFY.subject)])
        assert_expectations()

    async def test_taken_address_answers_like_a_new_one(self, fx_visitor: Visitor, fx_mail: MailLog) -> None:
        """Verify registering a taken address looks like success, mails its owner and leaves the account alone.

        :param fx_visitor: Signed-out visitor of the application.
        :type fx_visitor: Visitor
        :param fx_mail: Mail the application wrote to the log.
        :type fx_mail: MailLog
        """
        await fx_visitor.sign_up(EMAIL)
        fx_mail.clear()
        response = await fx_visitor.register(EMAIL, NEW_PASSWORD)

        expect(response.status_code == HTTPStatus.CREATED)
        expect(response.json().keys() == AccountRead.model_json_schema()['properties'].keys())
        expect(AccountRead.model_validate(response.json()).is_verified is False)
        expect([message.subject for message in fx_mail.sent] == [AccountMail.ALREADY_REGISTERED.subject])

        expect((await fx_visitor.login(EMAIL, NEW_PASSWORD)).status_code == HTTPStatus.BAD_REQUEST)
        expect((await fx_visitor.login(EMAIL)).status_code == HTTPStatus.NO_CONTENT)
        assert_expectations()

    @pytest.mark.parametrize(
        'password',
        ['x' * (UserManager.password_min_length - 1), f'my address is {EMAIL}'],
        ids=['too-short', 'contains-email'],
    )
    async def test_weak_password_is_refused(self, fx_visitor: Visitor, fx_mail: MailLog, password: str) -> None:
        """Verify a password breaking a rule is refused with a reason, and no account is created.

        :param fx_visitor: Signed-out visitor of the application.
        :type fx_visitor: Visitor
        :param fx_mail: Mail the application wrote to the log.
        :type fx_mail: MailLog
        :param password: Password that breaks one of the rules.
        :type password: str
        """
        response = await fx_visitor.register(EMAIL, password)

        expect(response.status_code == HTTPStatus.BAD_REQUEST)
        expect(response.json()[DETAIL_FIELD]['code'] == ErrorCode.REGISTER_INVALID_PASSWORD)
        expect(not fx_mail.sent)
        assert_expectations()


class TestVerify:
    """Tests for POST /auth/verify."""

    async def test_mailed_token_verifies_account(self, fx_visitor: Visitor) -> None:
        """Verify the token from the mail marks the account verified.

        :param fx_visitor: Signed-out visitor of the application.
        :type fx_visitor: Visitor
        """
        await fx_visitor.register(EMAIL)
        response = await fx_visitor.verify()
        expect(response.status_code == HTTPStatus.OK)
        expect(AccountRead.model_validate(response.json()).is_verified is True)
        assert_expectations()

    async def test_forged_token_is_refused(self, fx_browser: httpx.AsyncClient) -> None:
        """Verify a token not signed by the application is refused.

        :param fx_browser: Signed-out client that passes the CSRF check.
        :type fx_browser: httpx.AsyncClient
        """
        response = await fx_browser.post(VERIFY_PATH, json={TOKEN_PARAMETER: 'not-a-token'})
        assert response.status_code == HTTPStatus.BAD_REQUEST


class TestLogin:
    """Tests for POST /auth/login."""

    async def test_unverified_account_cannot_sign_in(self, fx_visitor: Visitor) -> None:
        """Verify signing in requires a confirmed address, and no session is handed out before.

        :param fx_visitor: Signed-out visitor of the application.
        :type fx_visitor: Visitor
        """
        await fx_visitor.register(EMAIL)
        response = await fx_visitor.login(EMAIL)
        expect(response.status_code == HTTPStatus.BAD_REQUEST)
        expect(response.json()[DETAIL_FIELD] == ErrorCode.LOGIN_USER_NOT_VERIFIED)
        expect(SESSION_COOKIE not in response.cookies)
        assert_expectations()

    async def test_session_cookie_is_http_only_and_lax(self, fx_visitor: Visitor, fx_settings: Settings) -> None:
        """Verify signing in sets the session in an HttpOnly, SameSite=Lax cookie living as long as configured.

        :param fx_visitor: Signed-out visitor of the application.
        :type fx_visitor: Visitor
        :param fx_settings: Settings of the suite, holding the session lifetime.
        :type fx_settings: Settings
        """
        response = await fx_visitor.sign_up(EMAIL)
        cookie = _session_cookie_header(response)
        expect(response.status_code == HTTPStatus.NO_CONTENT)
        expect('HttpOnly' in cookie)
        expect('SameSite=lax' in cookie)
        expect(f'Max-Age={fx_settings.auth.session_lifetime_seconds}' in cookie)
        assert_expectations()

    async def test_unknown_address_and_wrong_password_look_the_same(self, fx_visitor: Visitor) -> None:
        """Verify a failed sign-in does not tell whether the address is registered.

        :param fx_visitor: Signed-out visitor of the application.
        :type fx_visitor: Visitor
        """
        await fx_visitor.sign_up(EMAIL)
        await fx_visitor.client.post(LOGOUT_PATH)
        wrong_password = await fx_visitor.login(EMAIL, NEW_PASSWORD)
        unknown_address = await fx_visitor.login(OTHER_EMAIL)
        expect(wrong_password.status_code == unknown_address.status_code == HTTPStatus.BAD_REQUEST)
        expect(wrong_password.json() == unknown_address.json())
        assert_expectations()


@pytest.mark.usefixtures('fx_actor_route')
class TestCurrentActor:
    """Tests for the actor of Access."""

    async def test_resolves_the_signed_in_account(self, fx_visitor: Visitor) -> None:
        """Verify ``Access`` resolves the account whose session the request carries.

        :param fx_visitor: Signed-out visitor of the application.
        :type fx_visitor: Visitor
        """
        registered = AccountRead.model_validate((await fx_visitor.register(EMAIL)).json())
        await fx_visitor.verify()
        await fx_visitor.login(EMAIL)
        actor = await fx_visitor.client.get(ACTOR_PATH)
        me = AccountRead.model_validate((await fx_visitor.client.get(ME_PATH)).json())
        expect(actor.json() == str(registered.id))
        expect(me.email == EMAIL)
        assert_expectations()

    async def test_requires_sign_in(self, fx_browser: httpx.AsyncClient) -> None:
        """Verify a protected route refuses a request without a session.

        :param fx_browser: Signed-out client that passes the CSRF check.
        :type fx_browser: httpx.AsyncClient
        """
        response = await fx_browser.get(ACTOR_PATH)
        assert response.status_code == HTTPStatus.UNAUTHORIZED


class TestSecureCookie:
    """Tests for the Secure flag of the session cookie."""

    @pytest.fixture
    def fx_settings(self, fx_settings: Settings) -> Settings:
        """Return the suite's settings with secure cookies, as on a server behind HTTPS.

        :param fx_settings: Settings of the suite, which this fixture extends.
        :type fx_settings: Settings
        :returns: The same settings with ``cookie_secure`` on.
        :rtype: Settings
        """
        auth = fx_settings.auth.model_copy(update={'cookie_secure': True})
        return fx_settings.model_copy(update={'auth': auth})

    @pytest.fixture
    async def fx_client(self, fx_app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
        """Open a client over HTTPS, since it sends Secure cookies, the CSRF one included, only there.

        :param fx_app: The running application.
        :type fx_app: FastAPI
        :returns: Iterator yielding the client and closing it afterwards.
        :rtype: AsyncIterator[httpx.AsyncClient]
        """
        transport = httpx.ASGITransport(app=fx_app)
        async with httpx.AsyncClient(transport=transport, base_url=HTTPS_BASE_URL) as client:
            yield client

    async def test_secure_setting_marks_session_cookie(self, fx_visitor: Visitor) -> None:
        """Verify ``cookie_secure`` makes the session cookie Secure.

        :param fx_visitor: Signed-out visitor over HTTPS.
        :type fx_visitor: Visitor
        """
        response = await fx_visitor.sign_up(EMAIL)
        assert 'Secure' in _session_cookie_header(response)


class TestLogout:
    """Tests for POST /auth/logout."""

    async def test_logout_revokes_the_session(self, fx_visitor: Visitor) -> None:
        """Verify signing out clears the cookie and revokes its token on the server.

        :param fx_visitor: Signed-out visitor of the application.
        :type fx_visitor: Visitor
        """
        await fx_visitor.sign_up(EMAIL)
        token = fx_visitor.client.cookies[SESSION_COOKIE]
        response = await fx_visitor.client.post(LOGOUT_PATH)
        after_logout = await fx_visitor.client.get(ME_PATH)
        fx_visitor.client.cookies[SESSION_COOKIE] = token
        replayed = await fx_visitor.client.get(ME_PATH)
        expect(response.status_code == HTTPStatus.NO_CONTENT)
        expect(after_logout.status_code == HTTPStatus.UNAUTHORIZED)
        expect(replayed.status_code == HTTPStatus.UNAUTHORIZED)
        expect(token in replayed.request.headers.get('cookie', ''))
        assert_expectations()


class TestPasswordReset:
    """Tests for POST /auth/forgot-password and POST /auth/reset-password."""

    async def test_mailed_token_replaces_password(self, fx_visitor: Visitor, fx_mail: MailLog) -> None:
        """Verify the reset mail's token sets a new password and retires the old one.

        :param fx_visitor: Signed-out visitor of the application.
        :type fx_visitor: Visitor
        :param fx_mail: Mail the application wrote to the log.
        :type fx_mail: MailLog
        """
        await fx_visitor.sign_up(EMAIL)
        await fx_visitor.client.post(LOGOUT_PATH)

        forgot = await fx_visitor.client.post(FORGOT_PATH, json={EMAIL_FIELD: EMAIL})
        token = fx_mail.token(AccountMail.RESET.subject)
        reset = await fx_visitor.client.post(RESET_PATH, json={TOKEN_PARAMETER: token, PASSWORD_FIELD: NEW_PASSWORD})

        expect(forgot.status_code == HTTPStatus.ACCEPTED)
        expect(reset.status_code == HTTPStatus.OK)
        expect((await fx_visitor.login(EMAIL)).status_code == HTTPStatus.BAD_REQUEST)
        expect((await fx_visitor.login(EMAIL, NEW_PASSWORD)).status_code == HTTPStatus.NO_CONTENT)
        assert_expectations()

    async def test_reset_ends_every_session_of_the_account(
        self, fx_visitor: Visitor, fx_mail: MailLog, fx_app: FastAPI
    ) -> None:
        """Verify a session opened before the reset gets 401 afterwards, and no session row of the account is left.

        :param fx_visitor: Signed-out visitor of the application.
        :type fx_visitor: Visitor
        :param fx_mail: Mail the application wrote to the log.
        :type fx_mail: MailLog
        :param fx_app: The running application, whose container reads the session rows.
        :type fx_app: FastAPI
        """
        await fx_visitor.sign_up(EMAIL)
        old = fx_visitor.client.cookies[SESSION_COOKIE]
        await fx_visitor.client.post(FORGOT_PATH, json={EMAIL_FIELD: EMAIL})
        token = fx_mail.token(AccountMail.RESET.subject)
        before = await _status_with_session(fx_visitor.client, old)

        await fx_visitor.client.post(RESET_PATH, json={TOKEN_PARAMETER: token, PASSWORD_FIELD: NEW_PASSWORD})

        async with fx_app.state.dishka_container() as scope:
            stored = await (await scope.get(AccessTokenDatabase)).get_by_token(old)
        expect(before == HTTPStatus.OK)
        expect(await _status_with_session(fx_visitor.client, old) == HTTPStatus.UNAUTHORIZED)
        expect(stored is None)
        assert_expectations()

    async def test_unknown_address_answers_like_a_known_one(
        self, fx_browser: httpx.AsyncClient, fx_mail: MailLog
    ) -> None:
        """Verify asking to reset an unregistered address is accepted silently and sends nothing.

        :param fx_browser: Signed-out client that passes the CSRF check.
        :type fx_browser: httpx.AsyncClient
        :param fx_mail: Mail the application wrote to the log.
        :type fx_mail: MailLog
        """
        response = await fx_browser.post(FORGOT_PATH, json={EMAIL_FIELD: OTHER_EMAIL})
        expect(response.status_code == HTTPStatus.ACCEPTED)
        expect(not fx_mail.sent)
        assert_expectations()


class TestUpdateMe:
    """Tests for PATCH /users/me."""

    async def test_password_can_be_changed(self, fx_visitor: Visitor) -> None:
        """Verify the signed-in account can set a new password.

        :param fx_visitor: Signed-out visitor of the application.
        :type fx_visitor: Visitor
        """
        await fx_visitor.sign_up(EMAIL)
        response = await fx_visitor.client.patch(ME_PATH, json={PASSWORD_FIELD: NEW_PASSWORD})
        await fx_visitor.client.post(LOGOUT_PATH)
        expect(response.status_code == HTTPStatus.OK)
        expect((await fx_visitor.login(EMAIL, NEW_PASSWORD)).status_code == HTTPStatus.NO_CONTENT)
        assert_expectations()

    async def test_new_password_ends_the_other_sessions_and_keeps_the_current_one(self, fx_visitor: Visitor) -> None:
        """Verify changing the password signs the account's other sessions out, and the session that changed it stays.

        :param fx_visitor: Signed-out visitor of the application.
        :type fx_visitor: Visitor
        """
        await fx_visitor.sign_up(EMAIL)
        other = fx_visitor.client.cookies[SESSION_COOKIE]
        await fx_visitor.login(EMAIL)
        current = fx_visitor.client.cookies[SESSION_COOKIE]
        before = await _status_with_session(fx_visitor.client, other)

        response = await fx_visitor.client.patch(ME_PATH, json={PASSWORD_FIELD: NEW_PASSWORD})

        expect(other != current)
        expect(before == HTTPStatus.OK)
        expect(response.status_code == HTTPStatus.OK)
        expect(await _status_with_session(fx_visitor.client, other) == HTTPStatus.UNAUTHORIZED)
        expect(await _status_with_session(fx_visitor.client, current) == HTTPStatus.OK)
        assert_expectations()

    async def test_email_cannot_be_changed(self, fx_visitor: Visitor) -> None:
        """Verify an address change is refused before it could tell whether the new address is taken.

        :param fx_visitor: Signed-out visitor of the application.
        :type fx_visitor: Visitor
        """
        await fx_visitor.sign_up(EMAIL)
        response = await fx_visitor.client.patch(ME_PATH, json={EMAIL_FIELD: OTHER_EMAIL})
        assert response.status_code == HTTPStatus.UNPROCESSABLE_CONTENT


class TestUserRoutes:
    """Tests for the routes under /users, of which only those of the signed-in account are mounted."""

    async def test_current_account_is_returned(self, fx_visitor: Visitor) -> None:
        """Verify ``GET /users/me`` answers with the account of the session.

        :param fx_visitor: Signed-out visitor of the application.
        :type fx_visitor: Visitor
        """
        await fx_visitor.sign_up(EMAIL)
        response = await fx_visitor.client.get(ME_PATH)
        account = AccountRead.model_validate(response.json())
        expect(response.status_code == HTTPStatus.OK)
        expect(account.email == EMAIL)
        expect(account.is_verified is True)
        expect('is_superuser' not in response.json())
        assert_expectations()

    @pytest.mark.parametrize('method', ['GET', 'PATCH', 'DELETE'])
    async def test_account_by_identifier_is_not_offered(self, fx_visitor: Visitor, method: str) -> None:
        """Verify an account cannot be read, changed or deleted by its identifier, even by a signed-in one.

        :param fx_visitor: Signed-out visitor of the application.
        :type fx_visitor: Visitor
        :param method: HTTP method of the request.
        :type method: str
        """
        account = AccountRead.model_validate((await fx_visitor.register(EMAIL)).json())
        await fx_visitor.verify()
        await fx_visitor.login(EMAIL)
        for identifier in (account.id, uuid4()):
            response = await fx_visitor.client.request(method, f'{USERS_PATH}/{identifier}', json={})
            expect(response.status_code == HTTPStatus.NOT_FOUND)
        assert_expectations()


class TestHashingOffTheLoop:
    """Tests that argon2id runs in a worker thread, so a hash or a check never stalls the event loop.

    The application runs in the thread of the test's event loop, so a call recorded on any other thread was made off
    the loop. Each test clears the record after its setup, so it holds only the request the test is about.
    """

    async def test_recording_sees_a_call_made_on_the_loop(self, fx_hash_calls: HashCalls) -> None:
        """Verify the record shows a hash made on the loop's own thread, so an empty verdict below cannot be blind.

        :param fx_hash_calls: Record of the password helper calls of the test.
        :type fx_hash_calls: HashCalls
        """
        RecordingPasswordHelper(fx_hash_calls).hash(PASSWORD)
        expect(fx_hash_calls.steps == [HashStep.HASH])
        expect(fx_hash_calls.threads == {threading.get_ident()})
        assert_expectations()

    async def test_registration_hashes_off_the_loop(self, fx_visitor: Visitor, fx_hash_calls: HashCalls) -> None:
        """Verify registering an account hashes its password once, in a worker thread.

        :param fx_visitor: Signed-out visitor of the application.
        :type fx_visitor: Visitor
        :param fx_hash_calls: Record of the password helper calls of the test.
        :type fx_hash_calls: HashCalls
        """
        await fx_visitor.register(EMAIL)
        expect(fx_hash_calls.steps == [HashStep.HASH])
        expect(threading.get_ident() not in fx_hash_calls.threads)
        assert_expectations()

    async def test_taken_address_hashes_off_the_loop(self, fx_visitor: Visitor, fx_hash_calls: HashCalls) -> None:
        """Verify registering a taken address still spends one hash, in a worker thread.

        :param fx_visitor: Signed-out visitor of the application.
        :type fx_visitor: Visitor
        :param fx_hash_calls: Record of the password helper calls of the test.
        :type fx_hash_calls: HashCalls
        """
        await fx_visitor.sign_up(EMAIL)
        fx_hash_calls.clear()
        await fx_visitor.register(EMAIL, NEW_PASSWORD)
        expect(fx_hash_calls.steps == [HashStep.HASH])
        expect(threading.get_ident() not in fx_hash_calls.threads)
        assert_expectations()

    async def test_sign_in_checks_off_the_loop(self, fx_visitor: Visitor, fx_hash_calls: HashCalls) -> None:
        """Verify signing in with the right password checks it once, in a worker thread.

        :param fx_visitor: Signed-out visitor of the application.
        :type fx_visitor: Visitor
        :param fx_hash_calls: Record of the password helper calls of the test.
        :type fx_hash_calls: HashCalls
        """
        await fx_visitor.sign_up(EMAIL)
        await fx_visitor.client.post(LOGOUT_PATH)
        fx_hash_calls.clear()
        response = await fx_visitor.login(EMAIL)
        expect(response.status_code == HTTPStatus.NO_CONTENT)
        expect(fx_hash_calls.steps == [HashStep.VERIFY])
        expect(threading.get_ident() not in fx_hash_calls.threads)
        assert_expectations()

    async def test_wrong_password_checks_off_the_loop(self, fx_visitor: Visitor, fx_hash_calls: HashCalls) -> None:
        """Verify signing in with a wrong password checks it once, in a worker thread, and is refused.

        :param fx_visitor: Signed-out visitor of the application.
        :type fx_visitor: Visitor
        :param fx_hash_calls: Record of the password helper calls of the test.
        :type fx_hash_calls: HashCalls
        """
        await fx_visitor.sign_up(EMAIL)
        await fx_visitor.client.post(LOGOUT_PATH)
        fx_hash_calls.clear()
        response = await fx_visitor.login(EMAIL, NEW_PASSWORD)
        expect(response.status_code == HTTPStatus.BAD_REQUEST)
        expect(fx_hash_calls.steps == [HashStep.VERIFY])
        expect(threading.get_ident() not in fx_hash_calls.threads)
        assert_expectations()

    async def test_unknown_address_hashes_off_the_loop(self, fx_visitor: Visitor, fx_hash_calls: HashCalls) -> None:
        """Verify signing in with an unknown address spends one hash, in a worker thread, and is refused.

        :param fx_visitor: Signed-out visitor of the application.
        :type fx_visitor: Visitor
        :param fx_hash_calls: Record of the password helper calls of the test.
        :type fx_hash_calls: HashCalls
        """
        response = await fx_visitor.login(OTHER_EMAIL)
        expect(response.status_code == HTTPStatus.BAD_REQUEST)
        expect(fx_hash_calls.steps == [HashStep.HASH])
        expect(threading.get_ident() not in fx_hash_calls.threads)
        assert_expectations()

    async def test_forgot_password_hashes_off_the_loop(
        self, fx_visitor: Visitor, fx_hash_calls: HashCalls, fx_mail: MailLog
    ) -> None:
        """Verify asking to reset a password hashes the stored hash once for the token, in a worker thread.

        :param fx_visitor: Signed-out visitor of the application.
        :type fx_visitor: Visitor
        :param fx_hash_calls: Record of the password helper calls of the test.
        :type fx_hash_calls: HashCalls
        :param fx_mail: Mail the application wrote to the log.
        :type fx_mail: MailLog
        """
        await fx_visitor.sign_up(EMAIL)
        await fx_visitor.client.post(LOGOUT_PATH)

        fx_hash_calls.clear()
        response = await fx_visitor.client.post(FORGOT_PATH, json={EMAIL_FIELD: EMAIL})

        expect(response.status_code == HTTPStatus.ACCEPTED)
        expect([message.subject for message in fx_mail.sent][-1:] == [AccountMail.RESET.subject])
        expect(fx_hash_calls.steps == [HashStep.HASH])
        expect(threading.get_ident() not in fx_hash_calls.threads)
        assert_expectations()

    async def test_reset_password_checks_and_hashes_off_the_loop(
        self, fx_visitor: Visitor, fx_hash_calls: HashCalls, fx_mail: MailLog
    ) -> None:
        """Verify a reset checks the token's fingerprint, then hashes the new password, both in a worker thread.

        :param fx_visitor: Signed-out visitor of the application.
        :type fx_visitor: Visitor
        :param fx_hash_calls: Record of the password helper calls of the test.
        :type fx_hash_calls: HashCalls
        :param fx_mail: Mail the application wrote to the log.
        :type fx_mail: MailLog
        """
        await fx_visitor.sign_up(EMAIL)
        await fx_visitor.client.post(LOGOUT_PATH)
        await fx_visitor.client.post(FORGOT_PATH, json={EMAIL_FIELD: EMAIL})
        token = fx_mail.token(AccountMail.RESET.subject)

        fx_hash_calls.clear()
        response = await fx_visitor.client.post(RESET_PATH, json={TOKEN_PARAMETER: token, PASSWORD_FIELD: NEW_PASSWORD})

        expect(response.status_code == HTTPStatus.OK)
        expect(fx_hash_calls.steps == [HashStep.VERIFY, HashStep.HASH])
        expect(threading.get_ident() not in fx_hash_calls.threads)
        assert_expectations()

    async def test_password_change_hashes_off_the_loop(self, fx_visitor: Visitor, fx_hash_calls: HashCalls) -> None:
        """Verify changing the password of the signed-in account hashes the new one once, in a worker thread.

        :param fx_visitor: Signed-out visitor of the application.
        :type fx_visitor: Visitor
        :param fx_hash_calls: Record of the password helper calls of the test.
        :type fx_hash_calls: HashCalls
        """
        await fx_visitor.sign_up(EMAIL)
        fx_hash_calls.clear()
        response = await fx_visitor.client.patch(ME_PATH, json={PASSWORD_FIELD: NEW_PASSWORD})
        expect(response.status_code == HTTPStatus.OK)
        expect(fx_hash_calls.steps == [HashStep.HASH])
        expect(threading.get_ident() not in fx_hash_calls.threads)
        assert_expectations()
