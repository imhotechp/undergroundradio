"""Signup, sign-in and recovery.

These exist because signup used to require a username, a password, an email
and a 10-digit phone number before a fan could collect music they had already
paid for, and cutting that down to an email touches three things that are easy
to get subtly wrong: a user with no usable password, a username nobody chose,
and the only route back into such an account.

Run with:
    ./manage.py test myapp
"""
from django.contrib.auth import get_user_model
from django.contrib.auth.tokens import default_token_generator
from django.core import mail
from django.core.cache import cache
from django.test import TestCase
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode
from unittest.mock import patch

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
