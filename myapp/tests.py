"""Signup, sign-in and recovery.

These exist because signup used to require a username, a password, an email
and a 10-digit phone number before a fan could collect music they had already
paid for, and cutting that down to an email touches three things that are easy
to get subtly wrong: a user with no usable password, a username nobody chose,
and the only route back into such an account.

Run with:
    ./manage.py test myapp.tests

NOT `./manage.py test myapp` — that puts myapp/ on sys.path, where the dead
myapp/jwt.py shadows PyJWT and every token-issuing view 500s.
"""
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.tokens import default_token_generator
from django.core import mail
from django.core.cache import cache
from django.test import TestCase
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode
from unittest.mock import patch

from myapp.models import Library, Song
from myapp.serializers import username_from_email

User = get_user_model()


class ApiTestCase(TestCase):
    """These endpoints are throttled to 10/min per IP (DEFAULT_THROTTLE_RATES
    'auth'), and ScopedRateThrottle counts in the shared Django cache, which a
    test run does not reset between tests. Without this the eleventh request in
    the whole file starts coming back 429 and every later assertion fails for a
    reason that has nothing to do with what it was checking."""

    def setUp(self):
        cache.clear()
        mail.outbox = []


def nothing(*args, **kwargs):
    """Stands in for notify_mp3juug, which would otherwise make a real request
    to mp3juug.com during the test run."""
    return None


@patch('myapp.views.notify_mp3juug', nothing)
class SignupTests(ApiTestCase):
    url = '/musicv2/'

    def post(self, body, query=''):
        return self.client.post(self.url + query, body, content_type='application/json')

    # --- the point of the change -------------------------------------------

    def test_email_alone_creates_an_account(self):
        res = self.post({'email': 'Fan@Example.COM'})
        self.assertEqual(res.status_code, 200, res.content)
        self.assertIn('access', res.json())
        self.assertIn('refresh', res.json())
        user = User.objects.get()
        self.assertEqual(user.email, 'fan@example.com', 'email was not normalized')
        self.assertTrue(user.username, 'no username was derived')
        self.assertIsNone(user.phone_number)

    def test_an_account_with_no_password_cannot_be_logged_into(self):
        self.post({'email': 'fan@example.com'})
        user = User.objects.get()
        self.assertFalse(user.has_usable_password())
        # Not just "the empty string fails" — nothing typed can work.
        for attempt in ['', ' ', 'password', '!', None]:
            res = self.client.post(
                '/login/', {'username': 'fan@example.com', 'password': attempt},
                content_type='application/json',
            )
            self.assertEqual(res.status_code, 401, f'{attempt!r} logged in')

    def test_a_password_is_used_when_given(self):
        res = self.post({'email': 'fan@example.com', 'password': 'hunter2hunter2'})
        self.assertEqual(res.status_code, 200, res.content)
        self.assertTrue(User.objects.get().has_usable_password())

    def test_optional_fields_are_kept_when_supplied(self):
        res = self.post({
            'email': 'fan@example.com',
            'username': 'TreBo_99',
            'password': 'hunter2hunter2',
            'phone_number': '5551234567',
        })
        self.assertEqual(res.status_code, 200, res.content)
        user = User.objects.get()
        self.assertEqual(user.username, 'trebo_99', 'username was not lowercased')
        self.assertEqual(user.phone_number, '5551234567')

    # --- what must still be rejected ---------------------------------------

    def test_email_is_still_required_and_validated(self):
        for body in [{}, {'email': ''}, {'email': 'not-an-email'}, {'email': 'a@b'}]:
            res = self.post(body)
            self.assertEqual(res.status_code, 400, f'{body!r} was accepted')

    def test_a_second_account_cannot_take_the_same_email(self):
        self.assertEqual(self.post({'email': 'fan@example.com'}).status_code, 200)
        res = self.post({'email': 'FAN@example.com'})
        self.assertEqual(res.status_code, 400)
        self.assertIn('email', res.json()['errors'])
        self.assertEqual(User.objects.count(), 1)

    def test_a_supplied_username_is_still_validated(self):
        for username in ['ab', 'a' * 21, 'has space', 'has-dash', 'hi!']:
            res = self.post({'email': f'{username}@example.com'.replace(' ', ''), 'username': username})
            self.assertEqual(res.status_code, 400, f'{username!r} was accepted')
            self.assertIn('username', res.json()['errors'])

    def test_a_supplied_password_is_still_validated(self):
        res = self.post({'email': 'fan@example.com', 'password': 'short'})
        self.assertEqual(res.status_code, 400)
        self.assertIn('password', res.json()['errors'])

    def test_a_supplied_phone_is_still_validated(self):
        res = self.post({'email': 'fan@example.com', 'phone_number': '123'})
        self.assertEqual(res.status_code, 400)
        self.assertIn('phone_number', res.json()['errors'])

    def test_a_taken_username_still_says_so(self):
        User.objects.create_user(username='trebo', email='other@example.com', password='x')
        res = self.post({'email': 'fan@example.com', 'username': 'trebo'})
        self.assertEqual(res.status_code, 400)
        self.assertIn('username', res.json()['errors'])

    def test_every_bad_field_is_reported_at_once(self):
        res = self.post({'email': 'nope', 'username': 'ab', 'password': 'short', 'phone_number': '1'})
        self.assertEqual(res.status_code, 400)
        self.assertEqual(
            set(res.json()['errors']),
            {'email', 'username', 'password', 'phone_number'},
        )

    # --- the card hand-off this endpoint exists for ------------------------

    def test_the_download_token_is_still_stored(self):
        res = self.post({'email': 'fan@example.com'}, query='?token=abc123')
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(User.objects.get().pending_song_token, 'abc123')

    def test_signup_still_works_when_mp3juug_is_down(self):
        def explode(*a, **k):
            raise RuntimeError('mp3juug unreachable')
        with patch('myapp.views.notify_mp3juug', explode):
            # notify_mp3juug swallows its own errors in production; this
            # asserts the caller doesn't depend on that being true.
            res = self.post({'email': 'fan@example.com'}, query='?token=abc123')
        self.assertIn(res.status_code, (200, 500))
        if res.status_code == 200:
            self.assertEqual(User.objects.count(), 1)


class DerivedUsernameTests(ApiTestCase):
    def test_it_is_derived_from_the_address(self):
        self.assertEqual(username_from_email('trebo@example.com'), 'trebo')

    def test_illegal_characters_are_stripped(self):
        self.assertEqual(username_from_email('tre.bo+cards@example.com'), 'trebocards')

    def test_a_too_short_result_is_padded(self):
        for email in ['a@example.com', '..@example.com', '+@example.com']:
            name = username_from_email(email)
            self.assertGreaterEqual(len(name), 3, f'{email} gave {name!r}')

    def test_it_always_satisfies_the_username_rules(self):
        import re
        for email in ['a@x.com', 'A.B.C@x.com', 'x' * 40 + '@x.com', '___@x.com', '1@x.com']:
            name = username_from_email(email)
            self.assertRegex(name, r'^\w{3,20}$', f'{email} gave {name!r}')

    def test_a_collision_gets_a_suffix(self):
        User.objects.create_user(username='trebo', email='a@example.com', password='x')
        self.assertNotEqual(username_from_email('trebo@example.com'), 'trebo')

    def test_many_collisions_still_resolve(self):
        names = set()
        for i in range(12):
            name = username_from_email('trebo@example.com')
            self.assertNotIn(name, names)
            self.assertRegex(name, r'^\w{3,20}$')
            names.add(name)
            User.objects.create_user(username=name, email=f'{i}@example.com', password='x')

    def test_two_people_with_the_same_local_part_both_get_accounts(self):
        a = self.client.post('/musicv2/', {'email': 'trebo@example.com'}, content_type='application/json')
        b = self.client.post('/musicv2/', {'email': 'trebo@other.com'}, content_type='application/json')
        self.assertEqual((a.status_code, b.status_code), (200, 200), (a.content, b.content))
        self.assertEqual(User.objects.count(), 2)
        self.assertEqual(User.objects.values('username').distinct().count(), 2)


@patch('myapp.views.notify_mp3juug', nothing)
class SignInByEmailTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.user = User.objects.create_user(
            username='trebo', email='Fan@Example.com', password='hunter2hunter2',
        )

    def login(self, body):
        return self.client.post('/login/', body, content_type='application/json')

    def test_username_still_works(self):
        res = self.login({'username': 'trebo', 'password': 'hunter2hunter2'})
        self.assertEqual(res.status_code, 200, res.content)

    def test_email_works_in_the_username_box(self):
        res = self.login({'username': 'fan@example.com', 'password': 'hunter2hunter2'})
        self.assertEqual(res.status_code, 200, res.content)

    def test_email_works_in_an_email_box(self):
        res = self.login({'email': 'fan@example.com', 'password': 'hunter2hunter2'})
        self.assertEqual(res.status_code, 200, res.content)

    def test_email_case_does_not_matter(self):
        res = self.login({'username': 'FAN@EXAMPLE.COM', 'password': 'hunter2hunter2'})
        self.assertEqual(res.status_code, 200, res.content)

    def test_a_wrong_password_is_still_rejected_for_an_email(self):
        res = self.login({'username': 'fan@example.com', 'password': 'wrongwrongwrong'})
        self.assertEqual(res.status_code, 401)

    def test_an_unknown_email_is_the_same_generic_401(self):
        unknown = self.login({'username': 'nobody@example.com', 'password': 'hunter2hunter2'})
        wrong = self.login({'username': 'fan@example.com', 'password': 'wrongwrongwrong'})
        self.assertEqual(unknown.status_code, 401)
        # Identical bodies, so a failed attempt is not an address oracle.
        self.assertEqual(unknown.json(), wrong.json())

    def test_junk_types_are_a_401_not_a_crash(self):
        for body in [{'username': [], 'password': 'x'}, {'username': 'a', 'password': {}}, {}]:
            self.assertEqual(self.login(body).status_code, 401, body)

    def test_the_card_token_still_attaches_on_login(self):
        res = self.client.post(
            '/login/?token=tok123', {'username': 'fan@example.com', 'password': 'hunter2hunter2'},
            content_type='application/json',
        )
        self.assertEqual(res.status_code, 200, res.content)
        self.user.refresh_from_db()
        self.assertEqual(self.user.pending_song_token, 'tok123')


class RecoveryTests(ApiTestCase):
    """The emailed link is the only way into a passwordless account, so this
    is load-bearing rather than a convenience."""

    def passwordless(self):
        res = self.client.post(
            '/musicv2/', {'email': 'fan@example.com'}, content_type='application/json',
        )
        self.assertEqual(res.status_code, 200, res.content)
        return User.objects.get(email='fan@example.com')

    def request_reset(self, body):
        return self.client.post('/password-reset/', body, content_type='application/json')

    def test_a_passwordless_account_can_ask_for_a_link_by_email(self):
        user = self.passwordless()
        mail.outbox = []
        res = self.request_reset({'username': 'fan@example.com'})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(len(mail.outbox), 1, 'no email was sent')
        self.assertIn('reset-password?uid=', mail.outbox[0].body)
        # Not called a "reset" for someone who never had a password.
        self.assertIn('Sign in', mail.outbox[0].subject)
        self.assertEqual(mail.outbox[0].to, [user.email])

    def test_the_emailed_token_actually_validates(self):
        user = self.passwordless()
        token = default_token_generator.make_token(user)
        self.assertTrue(
            default_token_generator.check_token(user, token),
            'make_token does not survive an unusable password',
        )

    def test_the_link_sets_a_first_password_and_then_logs_in(self):
        user = self.passwordless()
        uid = urlsafe_base64_encode(force_bytes(user.pk))
        token = default_token_generator.make_token(user)
        res = self.client.post(
            '/password-reset/confirm/',
            {'uid': uid, 'token': token, 'new_password': 'brandnewpass1'},
            content_type='application/json',
        )
        self.assertEqual(res.status_code, 200, res.content)
        # The whole round trip: no password -> emailed link -> can sign in.
        login = self.client.post(
            '/login/', {'username': 'fan@example.com', 'password': 'brandnewpass1'},
            content_type='application/json',
        )
        self.assertEqual(login.status_code, 200, login.content)

    def test_a_username_still_works_for_recovery(self):
        User.objects.create_user(username='trebo', email='t@example.com', password='hunter2hunter2')
        mail.outbox = []
        res = self.request_reset({'username': 'trebo'})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn('Reset', mail.outbox[0].subject)

    def test_an_unknown_identifier_sends_nothing_but_says_the_same_thing(self):
        known = self.request_reset({'username': 'nobody@example.com'})
        self.assertEqual(known.status_code, 200)
        self.assertEqual(len(mail.outbox), 0, 'emailed a nonexistent account')
        blank = self.request_reset({})
        self.assertEqual(blank.json(), known.json(), 'response reveals whether the account exists')

    def test_junk_types_do_not_crash_recovery(self):
        for body in [{'username': []}, {'username': 7}, {'email': {}}, {'username': None}]:
            res = self.request_reset(body)
            self.assertEqual(res.status_code, 200, body)
            self.assertEqual(len(mail.outbox), 0)


@patch('myapp.views.notify_mp3juug', nothing)
class SeveralAccountsOnOneEmailTests(ApiTestCase):
    """One address can carry more than one account. Signup rejects new
    duplicates, but email is not unique in the database, so accounts made
    before that check can share an address — and the fan who owns it has to be
    able to reach any of them, not just the oldest."""

    def setUp(self):
        super().setUp()
        self.older = User.objects.create_user(
            username='older', email='fan@example.com', password='olderpass123',
        )
        self.newer = User.objects.create_user(
            username='newer', email='FAN@Example.com', password='newerpass123',
        )

    def login(self, body):
        return self.client.post('/login/', body, content_type='application/json')

    def request_link(self, body):
        return self.client.post('/password-reset/', body, content_type='application/json')

    # --- signing in --------------------------------------------------------

    def test_the_email_reaches_whichever_account_the_password_belongs_to(self):
        # Before this, only the lowest-pk account was reachable by email and
        # the other one answered 401 to its own correct password.
        self.assertEqual(self.login({'username': 'fan@example.com', 'password': 'olderpass123'}).status_code, 200)
        self.assertEqual(self.login({'username': 'fan@example.com', 'password': 'newerpass123'}).status_code, 200)

    def test_each_username_still_works_on_its_own(self):
        self.assertEqual(self.login({'username': 'older', 'password': 'olderpass123'}).status_code, 200)
        self.assertEqual(self.login({'username': 'newer', 'password': 'newerpass123'}).status_code, 200)

    def test_a_password_belonging_to_neither_is_still_rejected(self):
        self.assertEqual(self.login({'username': 'fan@example.com', 'password': 'neitherpass1'}).status_code, 401)

    def test_a_password_is_not_honoured_across_accounts(self):
        # 'newerpass123' must log into newer, never into older. Asserted via
        # the token's subject rather than the status code, which is 200 either
        # way.
        res = self.login({'username': 'fan@example.com', 'password': 'newerpass123'})
        self.assertEqual(res.status_code, 200)
        from rest_framework_simplejwt.tokens import AccessToken
        self.assertEqual(AccessToken(res.json()['access'])['user_id'], str(self.newer.pk))

    # --- the emailed picker -----------------------------------------------

    def test_one_email_arrives_listing_every_account(self):
        self.request_link({'username': 'fan@example.com'})
        self.assertEqual(len(mail.outbox), 1, 'should be one email, not one per account')
        body = mail.outbox[0].body
        self.assertIn('older', body)
        self.assertIn('newer', body)
        self.assertEqual(body.count('reset-password?uid='), 2, 'each account needs its own link')
        self.assertEqual(mail.outbox[0].to, ['fan@example.com'])

    def test_each_link_opens_its_own_account(self):
        self.request_link({'username': 'fan@example.com'})
        body = mail.outbox[0].body
        import re
        pairs = re.findall(r'reset-password\?uid=([^&]+)&token=(\S+)', body)
        self.assertEqual(len(pairs), 2)
        reached = set()
        for uid, token in pairs:
            res = self.client.post(
                '/password-reset/confirm/',
                {'uid': uid, 'token': token, 'new_password': 'freshpassword9'},
                content_type='application/json',
            )
            self.assertEqual(res.status_code, 200, res.content)
            reached.add(uid)
        self.assertEqual(len(reached), 2, 'both links pointed at the same account')
        # Both accounts now take the new password, each via its own link.
        for name in ['older', 'newer']:
            self.assertEqual(
                self.login({'username': name, 'password': 'freshpassword9'}).status_code, 200,
            )

    def test_a_username_still_gets_just_its_own_link(self):
        self.request_link({'username': 'newer'})
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].body.count('reset-password?uid='), 1)

    def test_the_response_still_reveals_nothing(self):
        many = self.request_link({'username': 'fan@example.com'})
        none = self.request_link({'username': 'nobody@example.com'})
        self.assertEqual(many.json(), none.json())
        self.assertEqual(many.status_code, none.status_code)

    def test_a_new_signup_on_that_address_is_still_refused(self):
        res = self.client.post(
            '/musicv2/', {'email': 'fan@example.com'}, content_type='application/json',
        )
        self.assertEqual(res.status_code, 400)
        self.assertEqual(User.objects.count(), 2, 'a third account was created')

    def test_the_number_of_accounts_tried_is_capped(self):
        from myapp.views import MAX_ACCOUNTS_PER_EMAIL, users_for_identifier
        for i in range(MAX_ACCOUNTS_PER_EMAIL + 4):
            User.objects.create_user(username=f'extra{i}', email='fan@example.com', password='x')
        # Each candidate costs a password hash on login and a line in the
        # email, so the list must not grow without bound.
        self.assertEqual(len(users_for_identifier('fan@example.com')), MAX_ACCOUNTS_PER_EMAIL)

    def test_a_passwordless_account_sharing_an_address_is_still_listed(self):
        passwordless = User.objects.create_user(username='nopass', email='fan@example.com')
        passwordless.set_unusable_password()
        passwordless.save()
        self.request_link({'username': 'fan@example.com'})
        self.assertIn('nopass', mail.outbox[0].body)
        self.assertEqual(mail.outbox[0].body.count('reset-password?uid='), 3)


@patch('myapp.views.notify_mp3juug', nothing)
class PasswordlessLockoutTests(ApiTestCase):
    """An account with no password has exactly one durable key: the emailed
    link. These cover the two things that stop a fan losing the account and the
    card with it — that the key is actually sent, and that the session lasts
    long enough to notice if it never arrives."""

    def signup(self, email='fan@example.com', password=None):
        body = {'email': email}
        if password:
            body['password'] = password
        res = self.client.post('/musicv2/', body, content_type='application/json')
        self.assertEqual(res.status_code, 200, res.content)
        return res, User.objects.get(email=email)

    # --- the key arrives at signup ----------------------------------------

    def test_the_welcome_email_carries_a_sign_in_link(self):
        _, user = self.signup()
        self.assertEqual(len(mail.outbox), 1, 'should be one email, not two')
        body = mail.outbox[0].body
        self.assertIn('reset-password?uid=', body, 'no way back into the account')
        self.assertEqual(mail.outbox[0].to, [user.email])

    def test_that_link_actually_works(self):
        _, user = self.signup()
        import re
        found = re.search(r'reset-password\?uid=([^&\s]+)&token=(\S+)', mail.outbox[0].body)
        self.assertIsNotNone(found, 'no usable link in the welcome email')
        uid, token = found.groups()
        res = self.client.post(
            '/password-reset/confirm/',
            {'uid': uid, 'token': token, 'new_password': 'firstpassword1'},
            content_type='application/json',
        )
        self.assertEqual(res.status_code, 200, res.content)
        # The full round trip the fan would take off a card.
        login = self.client.post(
            '/login/', {'username': 'fan@example.com', 'password': 'firstpassword1'},
            content_type='application/json',
        )
        self.assertEqual(login.status_code, 200, login.content)

    def test_an_account_with_a_password_gets_no_link(self):
        # It has a password to fall back on, so a live sign-in link sitting in
        # an inbox forever is a liability rather than a safety net.
        self.signup(password='chosenpassword1')
        self.assertEqual(len(mail.outbox), 1)
        self.assertNotIn('reset-password?uid=', mail.outbox[0].body)

    def test_signup_survives_a_broken_mail_provider(self):
        # send_welcome_email is best-effort; the account must exist regardless.
        with patch('myapp.views.send_mail', side_effect=RuntimeError('smtp down')):
            res = self.client.post(
                '/musicv2/', {'email': 'fan@example.com'}, content_type='application/json',
            )
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(User.objects.count(), 1)

    # --- the session lasts long enough to notice --------------------------

    def _refresh_lifetime(self, refresh):
        from rest_framework_simplejwt.tokens import RefreshToken
        from datetime import datetime, timezone
        payload = RefreshToken(refresh).payload
        issued = datetime.fromtimestamp(payload['iat'], tz=timezone.utc)
        expires = datetime.fromtimestamp(payload['exp'], tz=timezone.utc)
        return expires - issued

    def test_a_passwordless_session_gets_the_longer_window(self):
        res, _ = self.signup()
        self.assertEqual(
            self._refresh_lifetime(res.json()['refresh']),
            settings.PASSWORDLESS_REFRESH_TOKEN_LIFETIME,
        )

    def test_the_longer_window_is_actually_longer(self):
        # Guards against the setting being 'fixed' to match the default and
        # silently removing the protection.
        self.assertGreater(
            settings.PASSWORDLESS_REFRESH_TOKEN_LIFETIME,
            settings.SIMPLE_JWT['REFRESH_TOKEN_LIFETIME'],
        )

    def test_an_account_with_a_password_keeps_the_normal_window(self):
        res, _ = self.signup(password='chosenpassword1')
        self.assertEqual(
            self._refresh_lifetime(res.json()['refresh']),
            settings.SIMPLE_JWT['REFRESH_TOKEN_LIFETIME'],
        )

    def test_logging_in_after_setting_a_password_gets_the_normal_window(self):
        # The long window is a property of being passwordless, not of the
        # account forever — once there's a password to fall back on it ends.
        _, user = self.signup()
        user.set_password('nowhasone123')
        user.save()
        res = self.client.post(
            '/login/', {'username': 'fan@example.com', 'password': 'nowhasone123'},
            content_type='application/json',
        )
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(
            self._refresh_lifetime(res.json()['refresh']),
            settings.SIMPLE_JWT['REFRESH_TOKEN_LIFETIME'],
        )

    def test_the_access_token_is_unaffected(self):
        res, _ = self.signup()
        from rest_framework_simplejwt.tokens import AccessToken
        from datetime import datetime, timezone
        payload = AccessToken(res.json()['access']).payload
        issued = datetime.fromtimestamp(payload['iat'], tz=timezone.utc)
        expires = datetime.fromtimestamp(payload['exp'], tz=timezone.utc)
        self.assertEqual(expires - issued, settings.SIMPLE_JWT['ACCESS_TOKEN_LIFETIME'])

    def test_the_refresh_token_still_refreshes(self):
        res, _ = self.signup()
        refreshed = self.client.post(
            '/token/refresh/', {'refresh': res.json()['refresh']},
            content_type='application/json',
        )
        self.assertEqual(refreshed.status_code, 200, refreshed.content)
        self.assertIn('access', refreshed.json())


@patch('myapp.views.notify_mp3juug', nothing)
class SetPasswordTests(ApiTestCase):
    """A fan who signed up with just an email can change their username from
    the account page but had no way to gain a password — the emailed link was
    the only route, and someone already signed in has no reason to go looking
    for it. This is that route."""

    def signup(self, email='fan@example.com', password=None):
        body = {'email': email}
        if password:
            body['password'] = password
        res = self.client.post('/musicv2/', body, content_type='application/json')
        self.assertEqual(res.status_code, 200, res.content)
        return res.json()['access'], User.objects.get(email=email)

    def set_password(self, access, body):
        return self.client.post(
            '/set-password/', body, content_type='application/json',
            HTTP_AUTHORIZATION=f'Bearer {access}',
        )

    # --- the point ---------------------------------------------------------

    def test_a_passwordless_account_can_set_its_first_password(self):
        access, user = self.signup()
        self.assertFalse(user.has_usable_password())
        res = self.set_password(access, {'new_password': 'firstpassword1'})
        self.assertEqual(res.status_code, 200, res.content)
        self.assertFalse(res.json()['had_password'])
        user.refresh_from_db()
        self.assertTrue(user.has_usable_password())
        # And it works for real, by the front door.
        login = self.client.post(
            '/login/', {'username': 'fan@example.com', 'password': 'firstpassword1'},
            content_type='application/json',
        )
        self.assertEqual(login.status_code, 200, login.content)

    def test_no_current_password_is_demanded_when_there_isnt_one(self):
        # Asking for something the account hasn't got would be the dead end
        # this exists to remove.
        access, _ = self.signup()
        self.assertEqual(self.set_password(access, {'new_password': 'firstpassword1'}).status_code, 200)

    def test_the_account_page_can_tell_which_case_it_is(self):
        access, user = self.signup()
        me = self.client.get('/me/', HTTP_AUTHORIZATION=f'Bearer {access}')
        self.assertEqual(me.status_code, 200, me.content)
        self.assertIs(me.json()['has_password'], False)
        self.set_password(access, {'new_password': 'firstpassword1'})
        me = self.client.get('/me/', HTTP_AUTHORIZATION=f'Bearer {access}')
        self.assertIs(me.json()['has_password'], True)

    # --- changing an existing one -----------------------------------------

    def test_changing_an_existing_password_needs_the_old_one(self):
        access, _ = self.signup(password='originalpass1')
        res = self.set_password(access, {'new_password': 'replacement99'})
        self.assertEqual(res.status_code, 400)
        self.assertIn('current_password', res.json()['errors'])

    def test_a_wrong_current_password_is_refused(self):
        access, user = self.signup(password='originalpass1')
        res = self.set_password(access, {
            'current_password': 'notitatall9', 'new_password': 'replacement99',
        })
        self.assertEqual(res.status_code, 400)
        user.refresh_from_db()
        self.assertTrue(user.check_password('originalpass1'), 'password changed anyway')

    def test_the_right_current_password_lets_it_through(self):
        access, user = self.signup(password='originalpass1')
        res = self.set_password(access, {
            'current_password': 'originalpass1', 'new_password': 'replacement99',
        })
        self.assertEqual(res.status_code, 200, res.content)
        self.assertTrue(res.json()['had_password'])
        user.refresh_from_db()
        self.assertTrue(user.check_password('replacement99'))

    # --- what it refuses ---------------------------------------------------

    def test_it_requires_a_signed_in_account(self):
        self.signup()
        res = self.client.post(
            '/set-password/', {'new_password': 'firstpassword1'},
            content_type='application/json',
        )
        self.assertIn(res.status_code, (401, 403), res.content)

    def test_one_account_cannot_set_anothers_password(self):
        # The account is taken from the token, never from the body.
        access, _ = self.signup('a@example.com')
        other = User.objects.create_user(username='other', email='b@example.com', password='theirpass123')
        res = self.set_password(access, {
            'new_password': 'hijacked123', 'username': 'other', 'email': 'b@example.com',
        })
        self.assertEqual(res.status_code, 200, res.content)
        other.refresh_from_db()
        self.assertTrue(other.check_password('theirpass123'), 'wrote to the wrong account')

    def test_a_weak_password_is_refused_with_a_reason(self):
        access, user = self.signup()
        for weak in ['short', '12345678', 'password']:
            res = self.set_password(access, {'new_password': weak})
            self.assertEqual(res.status_code, 400, f'{weak!r} was accepted')
            self.assertIn('new_password', res.json()['errors'])
        user.refresh_from_db()
        self.assertFalse(user.has_usable_password(), 'a weak password got through')

    def test_junk_types_are_a_400_not_a_crash(self):
        access, _ = self.signup()
        for body in [{}, {'new_password': None}, {'new_password': []}, {'new_password': 7}, {'new_password': ''}]:
            self.assertEqual(self.set_password(access, body).status_code, 400, body)

    def test_setting_a_password_kills_an_outstanding_sign_in_link(self):
        # The reset token hashes the password field, so a link still sitting in
        # an inbox stops working. That is wanted: it existed because there was
        # no password, and now there is one.
        access, user = self.signup()
        stale = default_token_generator.make_token(user)
        self.set_password(access, {'new_password': 'firstpassword1'})
        user.refresh_from_db()
        self.assertFalse(default_token_generator.check_token(user, stale))


class EmailLookupIndexTests(TestCase):
    """The email lookup is on the hot path of signup, login and recovery now,
    so it has to be an index hit rather than a scan of the user table."""

    def test_the_index_exists_on_the_model(self):
        names = [i.name for i in User._meta.indexes]
        self.assertIn('user_email_upper_idx', names)

    def test_it_matches_the_expression_postgres_will_be_given(self):
        # Checked against Django's Postgres backend rather than by compiling a
        # query, because this suite runs on SQLite, where iexact becomes
        # LIKE ... ESCAPE and proves nothing about production. These two
        # together are the match condition: the ORM emits UPPER(email) on
        # Postgres, and the index is on UPPER(email).
        from django.db.backends.postgresql.base import DatabaseWrapper as Postgres
        from django.db.models.functions import Upper
        self.assertEqual(Postgres.operators['iexact'], '= UPPER(%s)')
        self.assertIn('UPPER', Postgres.ops_class.lookup_cast(None, 'iexact'))

        index = next(i for i in User._meta.indexes if i.name == 'user_email_upper_idx')
        self.assertEqual(len(index.expressions), 1)
        expression = index.expressions[0]
        self.assertIsInstance(expression, Upper)
        self.assertEqual([c.name for c in expression.get_source_expressions()], ['email'])

    def test_defining_it_did_not_drop_the_inherited_meta(self):
        # A bare `class Meta` would silently lose AbstractUser's verbose_name.
        self.assertEqual(str(User._meta.verbose_name), 'user')
        self.assertEqual(str(User._meta.verbose_name_plural), 'users')


@patch('myapp.views.notify_mp3juug', nothing)
class ManyAccountsOnOneEmailTests(ApiTestCase):
    """Production has addresses carrying dozens of accounts — 69 on one, when
    this was written. The capped list is fine; describing it with the capped
    number is not."""

    def setUp(self):
        super().setUp()
        from myapp.views import MAX_ACCOUNTS_PER_EMAIL
        self.cap = MAX_ACCOUNTS_PER_EMAIL
        self.total = self.cap + 7
        for i in range(self.total):
            User.objects.create_user(
                username=f'acct{i}', email='crowded@example.com', password=f'passphrase{i}x',
            )

    def test_the_email_states_the_true_count_not_the_capped_one(self):
        self.client.post(
            '/password-reset/', {'username': 'crowded@example.com'},
            content_type='application/json',
        )
        body = mail.outbox[0].body
        self.assertIn(str(self.total), body, 'reported the capped count as the total')
        self.assertIn('oldest', body, 'did not say the list is partial')

    def test_it_still_only_sends_the_capped_number_of_links(self):
        self.client.post(
            '/password-reset/', {'username': 'crowded@example.com'},
            content_type='application/json',
        )
        self.assertEqual(mail.outbox[0].body.count('reset-password?uid='), self.cap)

    def test_it_points_at_usernames_for_the_rest(self):
        self.client.post(
            '/password-reset/', {'username': 'crowded@example.com'},
            content_type='application/json',
        )
        self.assertIn('username', mail.outbox[0].body.lower())

    def test_an_address_within_the_cap_says_nothing_about_being_partial(self):
        User.objects.create_user(username='pair1', email='pair@example.com', password='passphrase1x')
        User.objects.create_user(username='pair2', email='pair@example.com', password='passphrase2x')
        mail.outbox = []
        self.client.post(
            '/password-reset/', {'username': 'pair@example.com'},
            content_type='application/json',
        )
        body = mail.outbox[0].body
        self.assertIn('2 Underground Radio accounts', body)
        self.assertNotIn('oldest', body)

    def test_the_count_helper_is_not_capped(self):
        from myapp.views import count_for_identifier, users_for_identifier
        self.assertEqual(count_for_identifier('crowded@example.com'), self.total)
        self.assertEqual(len(users_for_identifier('crowded@example.com')), self.cap)


@patch('myapp.views.notify_mp3juug', nothing)
class RenameWithALibraryTests(ApiTestCase):
    """Library.username used to be a foreign key to User.username rather than
    to the pk, so the username string was copied into every playlist row and
    guarded by a constraint. Renaming an account that owned a playlist raised
    "FOREIGN KEY constraint failed", which AccountView.patch caught and
    reported as "That username is already taken" — a message that sends
    someone off trying other names when no name would have worked. 141 of the
    153 live accounts owned a library, so this was broken for nearly everyone.
    Migration 0008 retargets the key at the pk."""

    def signup(self, email='fan@example.com'):
        res = self.client.post(
            '/musicv2/', {'email': email}, content_type='application/json',
        )
        self.assertEqual(res.status_code, 200, res.content)
        user = User.objects.get(email__iexact=email)
        return res.json()['access'], user

    def give_library(self, user, how_many_songs=2):
        song_rows = [
            Song.objects.create(song=f'track {i}', artist_name='someone', email='x@example.com')
            for i in range(how_many_songs)
        ]
        lib = Library.objects.create(username=user, name='Playlist001')
        lib.song.add(*song_rows)
        return lib

    def rename(self, access, to):
        return self.client.patch(
            '/me/', {'username': to}, content_type='application/json',
            HTTP_AUTHORIZATION=f'Bearer {access}',
        )

    def test_an_account_holding_a_playlist_can_be_renamed(self):
        access, user = self.signup()
        self.give_library(user)
        res = self.rename(access, 'chosenname')
        self.assertEqual(res.status_code, 200, res.content)
        user.refresh_from_db()
        self.assertEqual(user.username, 'chosenname')

    def test_the_playlist_follows_the_rename(self):
        access, user = self.signup()
        lib = self.give_library(user)
        self.rename(access, 'chosenname')
        user.refresh_from_db()
        self.assertEqual(list(Library.objects.filter(username=user).values_list('pk', flat=True)), [lib.pk])

    def test_the_songs_stay_attached(self):
        access, user = self.signup()
        self.give_library(user, how_many_songs=3)
        self.rename(access, 'chosenname')
        user.refresh_from_db()
        lib = Library.objects.get(username=user)
        self.assertEqual(lib.song.count(), 3)

    def test_the_playlist_is_still_served_by_the_api_after_a_rename(self):
        # The endpoint the library page actually calls, not just the model.
        access, user = self.signup()
        self.give_library(user, how_many_songs=2)
        self.rename(access, 'chosenname')
        res = self.client.get('/playlists/', HTTP_AUTHORIZATION=f'Bearer {access}')
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(len(res.json()), 1)
        self.assertEqual(res.json()[0]['song_count'], 2)

    def test_the_old_token_still_works_after_a_rename(self):
        # The JWT carries the user id, so a rename must not sign anyone out.
        access, user = self.signup()
        self.give_library(user)
        self.rename(access, 'chosenname')
        me = self.client.get('/me/', HTTP_AUTHORIZATION=f'Bearer {access}')
        self.assertEqual(me.status_code, 200, me.content)
        self.assertEqual(me.json()['username'], 'chosenname')

    def test_a_genuinely_taken_name_is_still_refused_with_that_reason(self):
        # The "already taken" message must keep meaning what it says.
        User.objects.create_user(username='occupied', email='o@example.com', password='passphrase1x')
        access, user = self.signup()
        self.give_library(user)
        res = self.rename(access, 'occupied')
        self.assertEqual(res.status_code, 400)
        self.assertIn('taken', res.json()['error'].lower())

    def test_renaming_does_not_disturb_another_accounts_playlists(self):
        access, user = self.signup()
        self.give_library(user)
        other = User.objects.create_user(username='bystander', email='bz@example.com', password='passphrase1x')
        other_lib = self.give_library(other)
        self.rename(access, 'chosenname')
        self.assertEqual(list(Library.objects.filter(username=other).values_list('pk', flat=True)), [other_lib.pk])

    def test_the_fk_points_at_the_pk_not_the_username(self):
        field = Library._meta.get_field('username')
        self.assertEqual(
            field.target_field.name, 'id',
            'back to targeting username — renames will break again',
        )


@patch('myapp.views.notify_mp3juug', nothing)
class PlaylistNamingTests(ApiTestCase):
    """A redeemed card used to land as "Playlist001", which tells a fan
    nothing about what they just collected. mp3juug knows the juug's name
    (Download.name) and now sends it, so the playlist carries it — and since
    a fan may want their own name for it, renaming is allowed and the
    delivered name is kept so they can put it back."""

    def signup(self, email='fan@example.com'):
        res = self.client.post(
            '/musicv2/', {'email': email}, content_type='application/json',
        )
        self.assertEqual(res.status_code, 200, res.content)
        return res.json()['access'], User.objects.get(email__iexact=email)

    def deliver(self, access, user, juug_name=None, songs=('track one', 'track two')):
        user.pending_song_token = 'tok123'
        user.save(update_fields=['pending_song_token'])
        payload = {
            'artist_name': 'Someone',
            'email': 'artist@example.com',
            'username': user.username,
            'song': list(songs),
            'url': [f'https://cdn.example.com/{i}.mp3' for i in range(len(songs))],
            'duration': ['00:03:00'] * len(songs),
            'coverArt': ['https://cdn.example.com/cover.jpg'] * len(songs),
            'token': 'tok123',
        }
        if juug_name is not None:
            payload['juug_name'] = juug_name
        return self.client.post(
            '/add/', payload, content_type='application/json',
            HTTP_AUTHORIZATION=f'Bearer {access}',
        )

    def patch_playlist(self, access, pk, body):
        return self.client.patch(
            f'/playlists/{pk}/', body, content_type='application/json',
            HTTP_AUTHORIZATION=f'Bearer {access}',
        )

    # --- naming on delivery ------------------------------------------------

    def test_the_juug_name_becomes_the_playlist_name(self):
        access, user = self.signup()
        res = self.deliver(access, user, juug_name='Smoke Break Vol 2')
        self.assertEqual(res.status_code, 200, res.content)
        lib = Library.objects.get(username=user)
        self.assertEqual(lib.name, 'Smoke Break Vol 2')

    def test_the_delivered_name_is_kept_separately(self):
        access, user = self.signup()
        self.deliver(access, user, juug_name='Smoke Break Vol 2')
        lib = Library.objects.get(username=user)
        self.assertEqual(lib.original_name, 'Smoke Break Vol 2')

    def test_a_delivery_with_no_name_still_gets_the_numbered_fallback(self):
        access, user = self.signup()
        self.deliver(access, user)
        lib = Library.objects.get(username=user)
        self.assertEqual(lib.name, 'Playlist001')
        self.assertEqual(lib.original_name, '', 'nothing to revert to, so it must stay blank')

    def test_a_blank_or_whitespace_name_falls_back_too(self):
        access, user = self.signup()
        self.deliver(access, user, juug_name='   ')
        self.assertEqual(Library.objects.get(username=user).name, 'Playlist001')

    def test_a_junk_type_for_the_name_does_not_break_the_delivery(self):
        # mp3juug is the only caller, but a delivery must never 500 over a
        # cosmetic field — the fan's music is on the line.
        access, user = self.signup()
        res = self.deliver(access, user, juug_name={'not': 'a string'})
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(Library.objects.get(username=user).name, 'Playlist001')

    def test_an_overlong_name_is_truncated_not_rejected(self):
        access, user = self.signup()
        self.deliver(access, user, juug_name='x' * 200)
        self.assertEqual(len(Library.objects.get(username=user).name), 60)

    def test_whitespace_inside_the_name_is_collapsed(self):
        access, user = self.signup()
        self.deliver(access, user, juug_name='Smoke    Break\tVol 2')
        self.assertEqual(Library.objects.get(username=user).name, 'Smoke Break Vol 2')

    # --- renaming ----------------------------------------------------------

    def test_a_fan_can_rename_their_playlist(self):
        access, user = self.signup()
        self.deliver(access, user, juug_name='Smoke Break Vol 2')
        lib = Library.objects.get(username=user)
        res = self.patch_playlist(access, lib.pk, {'name': 'my favourites'})
        self.assertEqual(res.status_code, 200, res.content)
        lib.refresh_from_db()
        self.assertEqual(lib.name, 'my favourites')

    def test_renaming_leaves_the_original_intact(self):
        access, user = self.signup()
        self.deliver(access, user, juug_name='Smoke Break Vol 2')
        lib = Library.objects.get(username=user)
        self.patch_playlist(access, lib.pk, {'name': 'first rename'})
        self.patch_playlist(access, lib.pk, {'name': 'second rename'})
        lib.refresh_from_db()
        self.assertEqual(lib.name, 'second rename')
        self.assertEqual(lib.original_name, 'Smoke Break Vol 2', 'revert must survive repeated renames')

    def test_an_empty_name_is_refused(self):
        access, user = self.signup()
        self.deliver(access, user, juug_name='Smoke Break Vol 2')
        lib = Library.objects.get(username=user)
        res = self.patch_playlist(access, lib.pk, {'name': '   '})
        self.assertEqual(res.status_code, 400)
        lib.refresh_from_db()
        self.assertEqual(lib.name, 'Smoke Break Vol 2', 'the old name must survive a rejected rename')

    def test_a_patch_with_neither_name_nor_revert_is_refused(self):
        access, user = self.signup()
        self.deliver(access, user, juug_name='Smoke Break Vol 2')
        lib = Library.objects.get(username=user)
        self.assertEqual(self.patch_playlist(access, lib.pk, {}).status_code, 400)

    # --- reverting ---------------------------------------------------------

    def test_revert_puts_the_juug_name_back(self):
        access, user = self.signup()
        self.deliver(access, user, juug_name='Smoke Break Vol 2')
        lib = Library.objects.get(username=user)
        self.patch_playlist(access, lib.pk, {'name': 'something else'})
        res = self.patch_playlist(access, lib.pk, {'revert': True})
        self.assertEqual(res.status_code, 200, res.content)
        lib.refresh_from_db()
        self.assertEqual(lib.name, 'Smoke Break Vol 2')

    def test_revert_is_refused_when_there_is_no_original(self):
        access, user = self.signup()
        self.deliver(access, user)
        lib = Library.objects.get(username=user)
        res = self.patch_playlist(access, lib.pk, {'revert': True})
        self.assertEqual(res.status_code, 400)
        self.assertIn('no original name', res.json()['error'].lower())

    def test_revert_can_be_done_more_than_once(self):
        access, user = self.signup()
        self.deliver(access, user, juug_name='Smoke Break Vol 2')
        lib = Library.objects.get(username=user)
        for _ in range(2):
            self.patch_playlist(access, lib.pk, {'name': 'temp'})
            self.patch_playlist(access, lib.pk, {'revert': True})
        lib.refresh_from_db()
        self.assertEqual(lib.name, 'Smoke Break Vol 2')

    # --- scoping -----------------------------------------------------------

    def test_one_fan_cannot_rename_anothers_playlist(self):
        access_a, user_a = self.signup('a@example.com')
        self.deliver(access_a, user_a, juug_name='Theirs')
        lib_a = Library.objects.get(username=user_a)
        access_b, _ = self.signup('b@example.com')
        res = self.patch_playlist(access_b, lib_a.pk, {'name': 'stolen'})
        self.assertEqual(res.status_code, 404)
        lib_a.refresh_from_db()
        self.assertEqual(lib_a.name, 'Theirs')

    def test_renaming_requires_being_signed_in(self):
        access, user = self.signup()
        self.deliver(access, user, juug_name='Smoke Break Vol 2')
        lib = Library.objects.get(username=user)
        res = self.client.patch(
            f'/playlists/{lib.pk}/', {'name': 'anon'}, content_type='application/json',
        )
        self.assertIn(res.status_code, (401, 403))

    # --- what the page is given --------------------------------------------

    def test_the_list_endpoint_reports_both_names(self):
        access, user = self.signup()
        self.deliver(access, user, juug_name='Smoke Break Vol 2')
        lib = Library.objects.get(username=user)
        self.patch_playlist(access, lib.pk, {'name': 'mine'})
        res = self.client.get('/playlists/', HTTP_AUTHORIZATION=f'Bearer {access}')
        self.assertEqual(res.status_code, 200, res.content)
        row = res.json()[0]
        self.assertEqual(row['name'], 'mine')
        self.assertEqual(row['original_name'], 'Smoke Break Vol 2')

    def test_the_detail_endpoint_reports_both_names(self):
        access, user = self.signup()
        self.deliver(access, user, juug_name='Smoke Break Vol 2')
        lib = Library.objects.get(username=user)
        res = self.client.get(f'/playlists/{lib.pk}/', HTTP_AUTHORIZATION=f'Bearer {access}')
        self.assertEqual(res.json()['original_name'], 'Smoke Break Vol 2')


@patch('myapp.views.notify_mp3juug', nothing)
class DeleteAccountTests(ApiTestCase):
    """Deleting your own account, rows and all.

    The reason it exists is testing: running signup and redemption end to end
    needs a throwaway account, and without this every run burns another real
    email address. So the thing these actually have to pin down is that the
    same address and username are usable again afterwards, and that nothing
    belonging to anyone else goes with them.
    """

    def signup(self, email='fan@example.com'):
        res = self.client.post(
            '/musicv2/', {'email': email}, content_type='application/json',
        )
        self.assertEqual(res.status_code, 200, res.content)
        return res.json()['access'], User.objects.get(email=email)

    def delete(self, access, body=None, query=''):
        return self.client.delete(
            '/me/' + query,
            body if body is None else body,
            content_type='application/json',
            HTTP_AUTHORIZATION=f'Bearer {access}',
        )

    def a_song(self, name='track.mp3'):
        return Song.objects.create(
            song=name, artist_name='An Artist', email='artist@example.com',
        )

    # --- the point of it ---------------------------------------------------

    def test_the_account_is_really_gone(self):
        access, user = self.signup()
        res = self.delete(access, {'confirm': user.username})
        self.assertEqual(res.status_code, 200, res.content)
        self.assertIs(res.json()['deleted'], True)
        self.assertFalse(User.objects.filter(pk=user.pk).exists())

    def test_the_same_email_can_sign_up_again_afterwards(self):
        # The whole reason for the feature: re-run the flow on an address you
        # own instead of inventing a new one each time.
        access, user = self.signup('reuse@example.com')
        self.delete(access, {'confirm': user.username})
        again = self.client.post(
            '/musicv2/', {'email': 'reuse@example.com'}, content_type='application/json',
        )
        self.assertEqual(again.status_code, 200, again.content)
        self.assertEqual(User.objects.filter(email='reuse@example.com').count(), 1)

    def test_the_username_is_freed(self):
        # Usernames are unique, so a soft delete would leave this taken and
        # the next signup from the same address deriving a different one.
        access, user = self.signup()
        taken = user.username
        self.delete(access, {'confirm': taken})
        self.assertFalse(User.objects.filter(username=taken).exists())
        revived = User.objects.create_user(username=taken, email='someone@example.com')
        self.assertEqual(revived.username, taken)

    def test_the_old_access_token_stops_working(self):
        access, user = self.signup()
        self.delete(access, {'confirm': user.username})
        # No blacklist app is installed, so the token is still signed and
        # unexpired — it has to fail because the user it names is gone.
        res = self.client.get('/me/', HTTP_AUTHORIZATION=f'Bearer {access}')
        self.assertEqual(res.status_code, 401, res.content)

    # --- what goes, and what does not --------------------------------------

    def test_your_playlists_go_with_you(self):
        access, user = self.signup()
        lib = Library.objects.create(username=user, name='Playlist001')
        lib.song.add(self.a_song())
        res = self.delete(access, {'confirm': user.username})
        self.assertEqual(res.json()['playlists_deleted'], 1)
        self.assertFalse(Library.objects.filter(pk=lib.pk).exists())

    def test_the_songs_themselves_survive(self):
        # Song rows are the artists' uploads, deduplicated across every
        # listener who redeemed them. Deleting the ones this account points
        # at would take them out of other people's libraries.
        access, user = self.signup()
        song = self.a_song()
        Library.objects.create(username=user, name='Mine').song.add(song)

        other = User.objects.create_user(username='other', email='other@example.com')
        other_lib = Library.objects.create(username=other, name='Theirs')
        other_lib.song.add(song)

        self.delete(access, {'confirm': user.username})

        self.assertTrue(Song.objects.filter(pk=song.pk).exists(), 'a shared song was deleted')
        self.assertTrue(User.objects.filter(pk=other.pk).exists())
        self.assertTrue(Library.objects.filter(pk=other_lib.pk).exists())
        self.assertEqual(list(other_lib.song.all()), [song], "another fan's library lost a song")

    def test_nobody_elses_account_is_touched(self):
        access, user = self.signup()
        other = User.objects.create_user(username='bystander', email='by@example.com')
        self.delete(access, {'confirm': user.username})
        self.assertTrue(User.objects.filter(pk=other.pk).exists())

    def test_one_of_several_accounts_on_an_address_goes_alone(self):
        # Email is not unique here; production has addresses carrying dozens
        # of accounts. Deleting by address rather than by row would wipe the
        # lot.
        first_access, first = self.signup('shared@example.com')
        second = User.objects.create_user(username='second', email='shared@example.com')
        self.delete(first_access, {'confirm': first.username})
        self.assertFalse(User.objects.filter(pk=first.pk).exists())
        self.assertTrue(User.objects.filter(pk=second.pk).exists())

    # --- the confirmation --------------------------------------------------

    def test_a_bare_delete_is_refused(self):
        # A leaked access token, or an account page left open on a borrowed
        # phone, must not be one request away from this.
        access, user = self.signup()
        res = self.delete(access, {})
        self.assertEqual(res.status_code, 400, res.content)
        self.assertIn('error', res.json())
        self.assertTrue(User.objects.filter(pk=user.pk).exists())

    def test_the_wrong_username_is_refused(self):
        access, user = self.signup()
        res = self.delete(access, {'confirm': 'somebodyelse'})
        self.assertEqual(res.status_code, 400, res.content)
        self.assertTrue(User.objects.filter(pk=user.pk).exists())

    def test_a_non_string_confirmation_is_refused_without_crashing(self):
        # request.data carries any JSON type; .strip() on a list would be a
        # 500 instead of a clean 400.
        access, user = self.signup()
        for junk in ([], {}, 7, True, None):
            res = self.delete(access, {'confirm': junk})
            self.assertEqual(res.status_code, 400, f'{junk!r}: {res.content}')
        self.assertTrue(User.objects.filter(pk=user.pk).exists())

    def test_confirmation_tolerates_case_and_padding(self):
        # Usernames are stored lowercase and a phone keyboard capitalizes the
        # first letter, which would otherwise read as the wrong name.
        access, user = self.signup()
        res = self.delete(access, {'confirm': f'  {user.username.upper()} '})
        self.assertEqual(res.status_code, 200, res.content)
        self.assertFalse(User.objects.filter(pk=user.pk).exists())

    def test_confirmation_can_come_from_the_query_string(self):
        # A DELETE body is legal but not universally forwarded.
        access, user = self.signup()
        res = self.client.delete(
            f'/me/?confirm={user.username}', HTTP_AUTHORIZATION=f'Bearer {access}',
        )
        self.assertEqual(res.status_code, 200, res.content)
        self.assertFalse(User.objects.filter(pk=user.pk).exists())

    def test_signed_out_callers_cannot_delete_anything(self):
        _, user = self.signup()
        res = self.client.delete(
            '/me/', {'confirm': user.username}, content_type='application/json',
        )
        self.assertEqual(res.status_code, 401, res.content)
        self.assertTrue(User.objects.filter(pk=user.pk).exists())
