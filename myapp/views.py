from rest_framework.response import Response
from rest_framework.views import APIView
from myapp.serializers import AccountSerializer, SongSerializer, LibrarySerializer
from rest_framework.permissions import AllowAny
from django.contrib.auth import authenticate, get_user_model
from django.db import IntegrityError
from django.shortcuts import get_object_or_404
from django.db.models import Count
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework_simplejwt.views import TokenRefreshView as BaseTokenRefreshView
from django.utils.dateparse import parse_duration
from django.core.mail import send_mail
from django.conf import settings
from django.contrib.auth.tokens import default_token_generator
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.utils.http import urlsafe_base64_encode, urlsafe_base64_decode
from django.utils.encoding import force_bytes, force_str
import re
import time
import functools
import requests
from django.db import connections
from django.db.utils import OperationalError
from myapp.models import Library, Song, VideoTranscodeJob

User = get_user_model()

HEX_COLOR_RE = re.compile(r'^#[0-9a-fA-F]{6}$')
# Mirrors mp3juug's own VIDEO_EXTENSIONS (src/backend/server.js) — kept in
# sync by hand since the two codebases don't share code.
VIDEO_EXTENSIONS = {'mp4', 'mov', 'webm', 'm4v'}


# Neon's pooled connection occasionally fails to establish at all (seen in
# Sentry as "OperationalError: ... SSL SYSCALL error: EOF detected" from
# inside psycopg's connect(), not a reused/stale connection — CONN_HEALTH_CHECKS
# only validates reuse, it can't help here). That's a transient network blip
# on Neon's or this VPS's side, not anything wrong with the request, and
# since it fails before any query runs, nothing has been written yet —
# retrying the whole view once, after forcing Django to drop the dead
# connection object, is safe and turns an intermittent 500 (a real failed
# delivery, from mp3juug's and the fan's perspective) into a slightly
# slower success.
def retry_on_db_connection_error(view_func):
    @functools.wraps(view_func)
    def wrapped(self, request, *args, **kwargs):
        try:
            return view_func(self, request, *args, **kwargs)
        except OperationalError as exc:
            print(f'retrying {request.path} after a DB connection error: {exc}', flush=True)
            connections['default'].close()
            time.sleep(0.5)
            return view_func(self, request, *args, **kwargs)
    return wrapped


def _media_type_for_url(url):
    if not url:
        return 'audio'
    ext = url.rsplit('.', 1)[-1].lower().split('?', 1)[0] if '.' in url else ''
    return 'video' if ext in VIDEO_EXTENSIONS else 'audio'
THEME_KEYS = {'bg', 'fg', 'navBg', 'accent'}


def notify_mp3juug(token, username, email, access_token):
    """Tells mp3juug.com a signup/login just completed so it can deliver the song
    the token references to this user's account. Best-effort: a slow or unreachable
    mp3juug.com must never block or break the caller's own signup/login response."""
    try:
        response = requests.get(
            'https://mp3juug.com/musicv2',
            headers={"Authorization": "Bearer " + access_token},
            params={'token': token, 'username': username, 'email': email},
            timeout=5,
        )
        print(
            'notify_mp3juug: token=%r username=%r status=%s body=%r'
            % (token, username, response.status_code, response.text[:500]),
            flush=True,
        )
    except requests.RequestException as e:
        print('notify_mp3juug failed:', e, flush=True)


def sign_in_link(user):
    """A single-use link that signs this account in and lets it set a password.
    Django's reset machinery, used for both jobs: the token hashes the password
    field, and an unusable password is still a value to hash, so it works for
    an account that has never had one."""
    uid = urlsafe_base64_encode(force_bytes(user.pk))
    token = default_token_generator.make_token(user)
    return f'https://undergroundradio.us/reset-password?uid={uid}&token={token}'


def tokens_for(user):
    """The access/refresh pair, as (access, refresh) strings.

    One place on purpose: the longer refresh window for a passwordless account
    is a rule about the account, not about which endpoint issued the token, and
    splitting it across the two call sites is how it would quietly stop
    applying to one of them. Refresh tokens aren't rotated
    (ROTATE_REFRESH_TOKENS is false), so the expiry set here is the one that
    lasts — refreshing hands back a new access token and keeps this refresh
    token."""
    jwt = RefreshToken.for_user(user)
    if not user.has_usable_password():
        jwt.set_exp(lifetime=settings.PASSWORDLESS_REFRESH_TOKEN_LIFETIME)
    # After set_exp, so the encoded refresh token carries the longer window.
    # The access token sets its own expiry from ACCESS_TOKEN_LIFETIME either
    # way and is unaffected.
    return str(jwt.access_token), str(jwt)


def send_welcome_email(user):
    """Best-effort account-creation confirmation — a slow or broken email
    provider must never block or break the signup response.

    For an account with no password this is also the only durable key to it:
    the session in the browser will lapse, and there is no password to fall
    back on. The link goes in the welcome email rather than a second message
    because this one already sends and said nothing actionable, so a fan ends
    up with a way back in at no extra cost to them or to our send volume.

    It does not verify the address — a mistyped one is accepted by SMTP and
    bounces later, and nothing here learns. It means a CORRECT address always
    has a way back."""
    passwordless = not user.has_usable_password()
    try:
        send_mail(
            subject='Welcome to Underground Radio',
            message=(
                (
                    f'Hey {user.username}, your account is ready.\n\n'
                    f'Start streaming at https://undergroundradio.us/home\n\n'
                    f'Keep this email. You signed up without a password, so '
                    f'this link is how you get back into your account on '
                    f'another device — it also lets you set a password, if you '
                    f'want one:\n\n{sign_in_link(user)}'
                ) if passwordless else (
                    f'Hey {user.username}, your account is ready.\n\n'
                    'Start streaming at https://undergroundradio.us/home'
                )
            ),
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[user.email],
            fail_silently=False,
        )
    except Exception as e:
        print('send_welcome_email failed:', e, flush=True)


# this will be ground (homepage)
# homepage, library, music streaming part
class HomeView(APIView):
    # Default IsAuthenticated (see REST_FRAMEWORK settings) — request.user must be
    # a real authenticated user for the Library filter below to mean anything.
    def get(self, request):
        libraries = Library.objects.filter(username=request.user)
        songs = Song.objects.filter(library__in=libraries).distinct()
        serializer = SongSerializer(songs, many=True)
        return Response(serializer.data)


# A user's playlists — each Library row is one playlist. "All Songs" (HomeView
# above) isn't one of these; it's the aggregate across every playlist a user has.
class PlaylistsView(APIView):
    def get(self, request):
        # annotate instead of library.song.count() per row in a loop — that
        # was one extra query per playlist instead of one query total
        libraries = Library.objects.filter(username=request.user).annotate(
            song_count=Count('song')
        )
        data = [
            {
                "id": library.pk,
                "name": library.name,
                # The page offers "revert" only when there is something to
                # revert to, and only when it differs from the current name.
                "original_name": library.original_name,
                "coverArt": library.coverArt,
                "song_count": library.song_count,
            }
            for library in libraries
        ]
        return Response(data)


MAX_PLAYLIST_NAME = 60


def clean_playlist_name(value):
    """'' for anything unusable, so callers can treat falsy as "no name".
    Collapses whitespace because a name is displayed, and a tab or a run of
    spaces pasted from a tracklist shouldn't reach the page."""
    if not isinstance(value, str):
        return ''
    return ' '.join(value.split())[:MAX_PLAYLIST_NAME]


class PlaylistDetailView(APIView):
    def get(self, request, pk):
        library = get_object_or_404(Library, pk=pk, username=request.user)
        serializer = SongSerializer(library.song.all(), many=True)
        return Response({
            "id": library.pk,
            "name": library.name,
            "original_name": library.original_name,
            "songs": serializer.data,
        })

    # Rename a playlist, or put the juug's original name back. Scoped by
    # username=request.user in the lookup, so a pk belonging to someone else
    # 404s rather than being renamed.
    @retry_on_db_connection_error
    def patch(self, request, pk):
        library = get_object_or_404(Library, pk=pk, username=request.user)

        if request.data.get('revert'):
            if not library.original_name:
                return Response(
                    {'error': 'This playlist has no original name to go back to.'},
                    status=400,
                )
            library.name = library.original_name
            library.save(update_fields=['name'])
            return Response({
                'id': library.pk, 'name': library.name,
                'original_name': library.original_name, 'reverted': True,
            })

        if 'name' not in request.data:
            return Response({'error': 'Send a name, or revert: true.'}, status=400)
        name = clean_playlist_name(request.data.get('name'))
        if not name:
            return Response(
                {'error': f'A playlist name must be 1 to {MAX_PLAYLIST_NAME} characters.'},
                status=400,
            )
        library.name = name
        library.save(update_fields=['name'])
        return Response({
            'id': library.pk, 'name': library.name,
            'original_name': library.original_name, 'reverted': False,
        })


class MeView(APIView):
    def get(self, request):
        user = request.user
        return Response({
            "username": user.username,
            "email": user.email,
            "phone_number": user.phone_number,
            "theme": user.theme,
            # Signup only needs an email, so an account can have no password at
            # all. The account page needs to know in order to offer "Set a
            # password" rather than "Change password", and to ask for the
            # current one only when there is one.
            "has_password": user.has_usable_password(),
        })

    # Partial update: each recognized top-level key is applied independently
    # so a client can send just the one thing that changed (e.g. only
    # 'username', or only 'theme', which itself merges into the saved theme
    # instead of replacing it outright).
    def patch(self, request):
        updated = {}

        if 'username' in request.data:
            username_raw = request.data.get('username')
            # request.data can hold any JSON type — a list/number/object here
            # would otherwise crash on .strip() with an unhandled 500 instead
            # of this clean 400.
            if not isinstance(username_raw, str):
                return Response({'error': 'Username must be between 3 and 20 characters.'}, status=400)
            username = username_raw.strip().lower()
            if len(username) < 3 or len(username) > 20:
                return Response({'error': 'Username must be between 3 and 20 characters.'}, status=400)
            if not re.match(r"^\w+$", username):
                return Response(
                    {'error': 'Only letters, numbers, and underscores are allowed in username.'},
                    status=400,
                )
            if User.objects.exclude(pk=request.user.pk).filter(username=username).exists():
                return Response({'error': 'That username is already taken.'}, status=400)
            request.user.username = username
            try:
                request.user.save(update_fields=['username'])
            except IntegrityError:
                return Response({'error': 'That username is already taken.'}, status=400)
            updated['username'] = username

        if 'theme' in request.data:
            theme = request.data.get('theme')
            if not isinstance(theme, dict):
                return Response({'error': 'theme must be an object'}, status=400)
            if not set(theme.keys()) <= THEME_KEYS:
                return Response({'error': 'invalid theme keys'}, status=400)
            for value in theme.values():
                if not isinstance(value, str) or not HEX_COLOR_RE.match(value):
                    return Response({'error': 'theme values must be hex colors like #rrggbb'}, status=400)
            request.user.theme = {**request.user.theme, **theme}
            request.user.save(update_fields=['theme'])
            updated['theme'] = request.user.theme

        if not updated:
            return Response({'error': 'Nothing to update.'}, status=400)

        return Response(updated)

    #. Deleting the account for real, rows and all, rather than flagging it
    #. inactive: the point is to be able to run signup/redemption again from
    #. the same address, and a soft delete leaves the username taken and the
    #. old libraries attached to it.
    #.
    #. The username has to be typed to confirm. A bare authenticated DELETE
    #. would make a leaked access token, or an account page left open on a
    #. borrowed phone, one request away from destroying the account, and
    #. there is nothing to undo it with. Asking for the password instead
    #. would be the stronger check but doesn't work here — signup needs only
    #. an email, so most accounts have no usable password to ask for.
    def delete(self, request):
        # Body or query string, for the same reason TokenRedeemView accepts
        # both: a DELETE body is legal but not universally forwarded.
        confirm = request.data.get('confirm') or request.query_params.get('confirm')
        if not isinstance(confirm, str) or confirm.strip().lower() != request.user.username.lower():
            return Response(
                {'error': 'Type your username exactly as it appears to confirm.'},
                status=400,
            )

        user = request.user
        # Read before the delete — afterwards the instance is unsaved and its
        # related manager has nothing to count.
        playlists = Library.objects.filter(username=user).count()
        username, email = user.username, user.email

        #. Song rows are deliberately left alone. They are the artists'
        #. uploads, deduplicated across every listener who ever redeemed
        #. them (LibraryView reuses an existing Song rather than inserting a
        #. second copy), so deleting the ones this account points at would
        #. pull songs out of other people's libraries. What goes is this
        #. account's Library rows and their song links, via CASCADE.
        user.delete()

        #. Logged because this is the one action in the app with nothing to
        #. roll back to — if someone reports an account vanished, this line
        #. is the only record that it was deleted on request.
        print(
            'account deleted: username=%r email=%r playlists=%d'
            % (username, email, playlists),
            flush=True,
        )
        # 200 with a body, not 204: the frontend's apiFetch calls
        # response.json() unconditionally and a bodyless success would throw
        # there, turning a completed delete into an error on screen.
        return Response({'deleted': True, 'playlists_deleted': playlists})


# Redeems a /musicv2?token=... link for a session that's already
# authenticated (e.g. opened in a browser that already has another tab
# logged in) — same effect as the token handling in AccountView/LoginView,
# just without forcing a re-login through a username/password form first.
# Reuses the caller's existing access token (no need to mint a new one) as
# the one handed to mp3juug.com.
#. One email address can have more than one account on it. Email is not unique
#. at the database level — AbstractUser doesn't make it so, and adding the
#. constraint needs an audit of existing rows first — so accounts created
#. before signup started rejecting duplicates can share an address.
#.
#. Everything that takes a typed identifier therefore works on a LIST. Picking
#. just the first match meant a second account on an address was reachable
#. only by its username, which is precisely the thing a fan who never chose
#. one doesn't know.
#.
#. Anything containing '@' is looked up by email, everything else by username,
#. which leaves every existing username login untouched. Ordered by pk so the
#. result is stable rather than whatever the planner returns.
#.
#. Capped because each candidate costs a password hash in LoginView below, and
#. an uncapped list would let one address with many accounts turn a single
#. login attempt into a lot of work. Five is far above anything real.
MAX_ACCOUNTS_PER_EMAIL = 5


def _accounts_matching(identifier):
    if not isinstance(identifier, str):
        return None
    cleaned = identifier.strip().lower()
    if not cleaned:
        return None
    if '@' in cleaned:
        return User.objects.filter(email__iexact=cleaned).order_by('pk')
    return User.objects.filter(username=cleaned)


def users_for_identifier(identifier):
    found = _accounts_matching(identifier)
    return [] if found is None else list(found[:MAX_ACCOUNTS_PER_EMAIL])


def count_for_identifier(identifier):
    """How many accounts the identifier really matches, which is not
    len(users_for_identifier(...)) — that is capped. Production has addresses
    carrying dozens of accounts, so a message built from the capped length
    stated a count that was simply false."""
    found = _accounts_matching(identifier)
    return 0 if found is None else found.count()


class TokenRedeemView(APIView):
    @retry_on_db_connection_error
    def post(self, request):
        token = request.query_params.get('token') or request.data.get('token')
        # query_params is always string-or-None, but request.data (the body)
        # can hold any JSON type — a non-string here saved fine on local
        # sqlite in testing, but Postgres (production) has no adapter for
        # binding a list/dict to a text column, so this guards against a
        # production-only crash sqlite wouldn't have shown.
        if not token or not isinstance(token, str):
            return Response({'error': 'token is required.'}, status=400)
        request.user.pending_song_token = token
        request.user.save(update_fields=['pending_song_token'])
        notify_mp3juug(token, request.user.username, request.user.email, str(request.auth))
        return Response({'detail': 'ok'})


# Create an account. This is the entry point for links like
# /musicv2?token=... from mp3juug.com — the token references a song that
# should be delivered to whoever completes signup through that link.
class AccountView(APIView):
    permission_classes = [AllowAny]
    throttle_scope = 'auth'

    @retry_on_db_connection_error
    def post(self, request):
        token = request.query_params.get('token')
        serializer = AccountSerializer(data=request.data)
        if not serializer.is_valid():
            # Keyed per-field so the frontend can show each error under its
            # own input instead of one generic message the user has to guess
            # the box for.
            field_errors = {field: str(msgs[0]) for field, msgs in serializer.errors.items()}
            return Response({'errors': field_errors}, status=400)

        try:
            user = serializer.save()
        except IntegrityError:
            # Only reachable for a username the caller actually typed —
            # AccountSerializer.create retries a derived one with a random
            # suffix rather than surfacing a name nobody chose.
            if request.data.get('username'):
                return Response({'errors': {'username': 'That username is already taken.'}}, status=400)
            return Response({'errors': {'email': 'Could not create that account. Try again.'}}, status=400)
        access_token, refresh_token = tokens_for(user)

        send_welcome_email(user)

        if token:
            user.pending_song_token = token
            user.save(update_fields=['pending_song_token'])
            notify_mp3juug(token, user.username, user.email, access_token)

        return Response({"access": access_token, "refresh": refresh_token})

# Login. Also doubles as the /musicv2?token=... entry point for a returning
# user — same as AccountView, if a token is present the song it references
# gets attached via the mp3juug.com notification below.
class LoginView(APIView):
    permission_classes = [AllowAny]
    throttle_scope = 'auth'

    @retry_on_db_connection_error
    def post(self, request):
        # request.data can hold any JSON type, not just the string a login
        # form would send — a list/number/object here would otherwise crash
        # on .strip() with an unhandled 500 instead of a clean 401. Doesn't
        # add any new length/format rejection (unlike the unused
        # LoginSerializer in serializers.py, which has min_length
        # constraints that could lock out a legitimate account with a
        # shorter-than-8-char password predating that rule) — this only
        # guards the type.
        username_raw = request.data.get("username") or request.data.get("email")
        password = request.data.get("password")
        if not isinstance(username_raw, str) or not isinstance(password, str):
            return Response({'error': 'Invalid credentials'}, status=401)
        # Usernames are always stored lowercased (see AccountSerializer.validate
        # and MeView.patch) — Postgres text equality is case-sensitive, so without
        # this, a mismatched case (e.g. a mobile keyboard auto-capitalizing the
        # first letter) looks exactly like a wrong password from the user's side.
        username = username_raw.strip().lower()
        token = request.query_params.get('token')
        if '@' in username:
            # authenticate() needs a username, and one address can have several.
            # Try each until the password fits, so a fan gets into whichever of
            # their accounts the password belongs to rather than only the
            # oldest. Reveals nothing: the response below is the same generic
            # 401 whether the address is unknown or the password is wrong.
            user = None
            for candidate in users_for_identifier(username):
                user = authenticate(username=candidate.username, password=password)
                if user:
                    break
        else:
            user = authenticate(username=username, password=password)
        if not user:
            # An account created without a password has an unusable one, so
            # check_password always fails here no matter what was typed. The
            # emailed link from /password-reset/ is how they get in, and the
            # frontend offers it alongside this error.
            return Response({'error': 'Invalid credentials'}, status=401)
        if not user.is_active:
            return Response({'error': 'User is inactive'}, status=401)
        access_token, refresh_token = tokens_for(user)

        if token:
            user.pending_song_token = token
            user.save(update_fields=['pending_song_token'])
            notify_mp3juug(token, user.username, user.email, access_token)

        return Response({"access": access_token, "refresh": refresh_token})


# Step 1 of forgot-password: emails a reset link if the username exists.
# Always returns the same response either way — revealing which usernames
# are/aren't registered would let an attacker enumerate accounts.
class PasswordResetRequestView(APIView):
    permission_classes = [AllowAny]
    throttle_scope = 'auth'

    def post(self, request):
        # Either box: a username, or the email the account was created with.
        # Anything that isn't a string is treated the same as nothing given
        # rather than crashing on .strip() — request.data can hold any JSON
        # type, and this endpoint's whole point is responding identically
        # either way.
        identifier = request.data.get('username')
        if not isinstance(identifier, str) or not identifier.strip():
            identifier = request.data.get('email')
        users = [u for u in users_for_identifier(identifier) if u.email]
        if users:
            # One email, one link per account, each labelled with its username.
            #
            # The choice is offered IN the email rather than on the page on
            # purpose. A picker on the page would tell anyone who types an
            # address which accounts live on it; sending the list to the
            # address itself discloses nothing, because whoever opens it
            # already controls the mailbox. The endpoint's answer stays
            # identical either way, which is what keeps it from being an
            # account oracle.
            links = [(user, sign_in_link(user)) for user in users]

            # "Reset" is the wrong word for an account that never had a
            # password — this link is simply the way in, and it sets the first
            # one. The token works the same either way: make_token hashes the
            # password field, and an unusable password is still a value to
            # hash.
            any_first_time = any(not u.has_usable_password() for u, _ in links)

            if len(links) == 1:
                user, link = links[0]
                body = (
                    (
                        f'Hey {user.username}, here is your sign-in link. '
                        f'It also lets you set a password, if you want one:'
                        f'\n\n{link}\n\n'
                        "If you didn't ask for this, you can ignore this email."
                    ) if not user.has_usable_password() else (
                        f'Hey {user.username}, someone requested a password reset '
                        f'for your account. If this was you, reset it here:\n\n'
                        f'{link}\n\n'
                        "If you didn't request this, you can ignore this email."
                    )
                )
            else:
                listed = '\n\n'.join(
                    f'{user.username}:\n{link}' for user, link in links
                )
                # The true count, not len(links), which is capped at
                # MAX_ACCOUNTS_PER_EMAIL. Saying "has 5 accounts" to someone
                # whose address carries 69 is worse than saying nothing, and
                # addresses like that exist.
                total = count_for_identifier(identifier)
                preamble = (
                    f'This email address has {total} Underground Radio '
                    f'accounts on it'
                )
                if total > len(links):
                    preamble += (
                        f'. Here are the {len(links)} oldest — if the one you '
                        f'want is not among them, log in with its username '
                        f'instead'
                    )
                body = (
                    f'{preamble}. Pick the one you want and open its link — '
                    f'each one signs you into that account, and lets you set '
                    f'a password for it:\n\n{listed}\n\n'
                    "If you didn't ask for this, you can ignore this email."
                )

            try:
                send_mail(
                    subject=(
                        'Your Underground Radio accounts' if len(links) > 1
                        else 'Sign in to Underground Radio' if any_first_time
                        else 'Reset your Underground Radio password'
                    ),
                    message=body,
                    from_email=settings.DEFAULT_FROM_EMAIL,
                    # Every account here shares the address, so this is one
                    # recipient however many accounts were listed.
                    recipient_list=[users[0].email],
                    fail_silently=False,
                )
            except Exception as e:
                print('send_password_reset_email failed:', e, flush=True)

        return Response({'detail': 'If that account exists, a reset link has been sent.'})


# Step 2: validates the token from the emailed link and sets the new password.
class PasswordResetConfirmView(APIView):
    permission_classes = [AllowAny]
    throttle_scope = 'auth'

    def post(self, request):
        uid = request.data.get('uid')
        token = request.data.get('token')
        new_password = request.data.get('new_password')
        # All three must actually be strings, not just truthy — confirmed by
        # testing directly: a non-string token (list/dict/number) crashes
        # default_token_generator.check_token with an unhandled AttributeError
        # ('list' object has no attribute 'split', etc.), and a non-string
        # new_password would crash set_password's hasher the same way. uid's
        # own decode failure is the one case already caught below (the
        # except there includes TypeError), but checking it here too keeps
        # the three checks uniform and fails fast before any of this runs.
        if (
            not isinstance(uid, str) or not uid
            or not isinstance(token, str) or not token
            or not isinstance(new_password, str) or not new_password
        ):
            return Response({'error': 'uid, token, and new_password are required.'}, status=400)

        try:
            pk = force_str(urlsafe_base64_decode(uid))
            user = User.objects.get(pk=pk)
        except (User.DoesNotExist, ValueError, TypeError, OverflowError):
            return Response({'error': 'Invalid or expired reset link.'}, status=400)

        if not default_token_generator.check_token(user, token):
            return Response({'error': 'Invalid or expired reset link.'}, status=400)

        try:
            validate_password(new_password, user=user)
        except DjangoValidationError as e:
            return Response({'error': ' '.join(e.messages)}, status=400)

        user.set_password(new_password)
        user.save(update_fields=['password'])
        return Response({'detail': 'Password reset successfully.'})


# Sets or changes the password of the account that is already signed in.
#
# Signup only requires an email, so an account can exist with no usable
# password — and until now the only way to get one was the emailed link, which
# someone already signed in has no reason to go hunting for. They could change
# their username here but never gain a password, which left a 30-day session
# as the only thing between them and losing the account for good.
#
# An existing password has to be proved before it's replaced. This runs on a
# live session, and a borrowed or briefly unlocked phone should not be enough
# to take an account over. An account with no password has nothing to prove,
# and demanding something it hasn't got would be the dead end this exists to
# remove.
class SetPasswordView(APIView):
    # Default permission is IsAuthenticated (see REST_FRAMEWORK settings), so
    # request.user below is always a real signed-in account.
    throttle_scope = 'auth'

    @retry_on_db_connection_error
    def post(self, request):
        new_password = request.data.get('new_password')
        current_password = request.data.get('current_password')
        # request.data can hold any JSON type, and a non-string would crash
        # the hasher with an unhandled 500 instead of this clean 400.
        if not isinstance(new_password, str) or not new_password:
            return Response({'errors': {'new_password': 'Enter a new password.'}}, status=400)

        user = request.user
        had_password = user.has_usable_password()
        if had_password and not (
            isinstance(current_password, str) and user.check_password(current_password)
        ):
            return Response(
                {'errors': {'current_password': 'That password is not right.'}}, status=400,
            )

        try:
            validate_password(new_password, user=user)
        except DjangoValidationError as e:
            return Response({'errors': {'new_password': ' '.join(e.messages)}}, status=400)

        user.set_password(new_password)
        user.save(update_fields=['password'])
        # Worth knowing: the reset-token generator hashes the password field,
        # so setting one here invalidates any sign-in link still sitting in an
        # inbox. That is the behaviour we want — the link was a way into an
        # account with no password, and now there is one.
        return Response({'detail': 'Password set.', 'had_password': had_password})


# Default DRF permission is IsAuthenticated, which needs a valid access
# token — exactly what a client refreshing an *expired* access token
# doesn't have. AllowAny here; the refresh token itself (in the body) is
# what actually gets validated by the base view.
class TokenRefreshView(BaseTokenRefreshView):
    permission_classes = [AllowAny]


class SongView(APIView):
    """Client (Next.js / frontend)
        ↓
        Cloudflare Worker (TS/JS)
        ↓
        R2 (streaming storage)

        Django (separate backend)
        ↓
        Postgres + auth + business logic"""
    # Default IsAuthenticated (see REST_FRAMEWORK settings). Not implemented yet —
    # previously returned None here, which 500'd for any authenticated caller.
    def get(self, request):
        return Response({"detail": "Not implemented yet."}, status=501)


def _as_list(value, count):
    """Normalizes a per-song field that may arrive as either a bare scalar
    (the convention artist_name/email already require for a single-song
    call) or a list (one entry per song in `song`). A scalar used to get
    blindly indexed below (urls[i]) — which, for a string, indexes into its
    individual *characters* instead of raising, silently truncating e.g. a
    url down to its first letter. Returns None when a scalar can't be
    unambiguously mapped onto more than one song."""
    if isinstance(value, list):
        return value
    if value in (None, ''):
        return []
    if count == 1:
        return [value]
    return None


class LibraryView(APIView):
    # Default IsAuthenticated (see REST_FRAMEWORK settings) — JWTAuthentication
    # already verified the token and set request.user before this runs, so the
    # library being modified is always the caller's own, never a client-supplied one.
    #
    # Safe to retry whole: every write below is already idempotent by design
    # (existing_song reuse, VideoTranscodeJob get_or_create, the Library
    # dedup skip) — mp3juug itself relies on being able to retry a delivery
    # ("open the link again") without double-adding anything.
    @retry_on_db_connection_error
    def post(self, request):
        # Redeeming a song requires the exact mp3juug.com token issued to this
        # account's most recent signup/login (see AccountView/LoginView) —
        # without this, any authenticated user could POST arbitrary song data
        # into their own library (and the shared Song table) with no relation
        # to a real token hand-off at all. Cleared on success below so a
        # token can't be replayed once redeemed; left intact on a validation
        # error so a genuinely malformed delivery attempt can be retried.
        token = request.query_params.get('token') or request.data.get('token')
        if not token or not request.user.pending_song_token or token != request.user.pending_song_token:
            return Response({'error': 'Invalid or missing token.'}, status=403)

        songs = request.data.get('song')
        if not isinstance(songs, list) or not songs:
            return Response({'error': 'song must be a non-empty list.'}, status=400)
        urls = _as_list(request.data.get('url'), len(songs))
        if urls is None:
            return Response({'error': 'url must be a list matching song when adding multiple songs.'}, status=400)
        durations = _as_list(request.data.get('duration'), len(songs))
        if durations is None:
            return Response({'error': 'duration must be a list matching song when adding multiple songs.'}, status=400)
        cover_arts = _as_list(request.data.get('coverArt'), len(songs))
        if cover_arts is None:
            return Response({'error': 'coverArt must be a list matching song when adding multiple songs.'}, status=400)
        results = []
        # Save each song individually since request song param is []
        for i, song_value in enumerate(songs):
            # copy reuqest.data since immutable & set one value at a time
            data = request.data.copy()
            data['song'] = song_value
            data['url'] = urls[i] if i < len(urls) else ''
            data['coverArt'] = cover_arts[i] if i < len(cover_arts) else ''
            data['media_type'] = _media_type_for_url(data['url'])
            # parse_duration('') parses as a real 0:00:00, not an error — omit
            # the key entirely when there's no value instead of storing a fake
            # zero duration for a song whose length just wasn't captured
            # Validate before handing it to SongSerializer — a malformed
            # duration (whatever shape the caller sent) used to fail the
            # entire song add, even though duration is just optional
            # metadata. Drop it instead of blocking the song.
            duration_value = durations[i] if i < len(durations) else ''
            if duration_value:
                # mp3juug sends a raw JS float (audio.duration), which often
                # carries far more decimal digits than parse_duration's
                # microsecond precision (6 digits) can match — e.g.
                # 116.32326530612245 — making an otherwise-valid duration
                # look unparseable. Round first.
                try:
                    duration_value = round(float(duration_value), 6)
                except (TypeError, ValueError):
                    pass
            if duration_value and parse_duration(str(duration_value)) is not None:
                data['duration'] = duration_value
            else:
                if duration_value:
                    print('dropping unparseable duration:', repr(duration_value), flush=True)
                data.pop('duration', None)

            # reuse an existing identical Song instead of creating a duplicate
            # row — e.g. a link opened twice, or the same song forwarded via
            # two different links, shouldn't fork into two Song records
            existing_song = Song.objects.filter(
                song=song_value,
                artist_name=data.get('artist_name'),
                email=data.get('email'),
            ).first()
            if existing_song:
                obj_pk = existing_song.pk
                # Refresh with fresher incoming data whenever a non-empty
                # value is given — not just when the existing field is
                # blank. Used to only backfill gaps, which meant an artist
                # re-uploading a fixed/better version of a song (same
                # title/artist/email) could never get the delivered URL to
                # actually update, since the original was already non-blank.
                update_fields = []
                if data.get('url') and existing_song.url != data['url']:
                    existing_song.url = data['url']
                    update_fields.append('url')
                    # A re-delivered video's url changed (e.g. re-uploaded) —
                    # the old hls_url points at renditions of the old file,
                    # so it's stale. Clear it and re-enqueue below.
                    if existing_song.media_type == 'video' and existing_song.hls_url:
                        existing_song.hls_url = ''
                        update_fields.append('hls_url')
                if data.get('coverArt') and existing_song.coverArt != data['coverArt']:
                    existing_song.coverArt = data['coverArt']
                    update_fields.append('coverArt')
                if data.get('duration'):
                    parsed = parse_duration(str(data['duration']))
                    if parsed is not None and existing_song.duration != parsed:
                        existing_song.duration = parsed
                        update_fields.append('duration')
                if existing_song.media_type != data['media_type']:
                    existing_song.media_type = data['media_type']
                    update_fields.append('media_type')
                if update_fields:
                    existing_song.save(update_fields=update_fields)
            else:
                # No resolvable stream URL (e.g. the Upload row this link
                # pointed at was deleted after the link was created) — skip
                # this song rather than create a library entry that looks
                # playable but isn't. Dropped, not a 400: unlike a missing
                # artist_name (fixable by re-uploading), there's no retry
                # that would ever fix a URL that genuinely no longer exists.
                if not data.get('url'):
                    print('skipping song with no resolvable url:', repr(song_value), flush=True)
                    continue
                song_serializer = SongSerializer(data=data)
                if song_serializer.is_valid():
                    # save song(s) to song table
                    obj = song_serializer.save()
                    obj_pk = obj.pk
                else:
                    print('errors:', song_serializer.errors, flush=True)
                    return Response(song_serializer.errors, status=400)

            # A video with no adaptive playlist yet needs a transcode job —
            # get_or_create makes this idempotent (re-delivery of the same
            # already-transcoded video is a no-op; a cleared hls_url from a
            # re-upload above correctly gets a fresh job).
            if data['media_type'] == 'video':
                song_row = existing_song if existing_song else obj
                if not song_row.hls_url:
                    job, created = VideoTranscodeJob.objects.get_or_create(song_id=obj_pk)
                    # A re-upload can clear hls_url on a song whose job
                    # already finished (or failed) last time — get_or_create
                    # alone would just return that stale row untouched,
                    # and the command only ever picks up 'pending' ones.
                    if not created and job.status in ('done', 'failed'):
                        job.status = 'pending'
                        job.error = ''
                        job.save(update_fields=['status', 'error'])

            # skip songs this user already has anywhere in their library —
            # re-redeeming the same link shouldn't duplicate the entry
            if Library.objects.filter(username=request.user, song__pk=obj_pk).exists():
                continue
            results.append(obj_pk)

        if not results:
            request.user.pending_song_token = None
            request.user.save(update_fields=['pending_song_token'])
            # `added: False` lets mp3juug's /musicv2 tell a genuine delivery
            # apart from a no-op — without it, redeeming a link against an
            # account that already has these songs still returned 200,
            # which mp3juug's response.ok check treated as a real success
            # and burned the one-time link/card for nothing.
            return Response({"song(s)": "already in library", "added": False})

        # same thing for library.. Library.coverArt is one scalar cover per
        # playlist, not per-song — cover_arts is now always a list (even for
        # one song), so use the first song's as this playlist's cover.
        data = request.data.copy()
        data['song'] = results
        data['coverArt'] = cover_arts[0] if cover_arts else ''
        # Library.name defaults to the literal string "Playlist001" — every
        # playlist a user ever got was named exactly that with no sequence
        # number, since nothing here ever overrode it. Number sequentially
        # per user instead. (Count-then-insert, not atomic — two concurrent
        # redemptions for the same user could in theory land on the same
        # number; low-risk for how infrequently this fires.)
        next_number = Library.objects.filter(username=request.user).count() + 1
        # mp3juug sends the juug's own name (Download.name — "Name this juug"
        # in their schema). Use it, because "Smoke Break Vol. 2" tells a fan
        # what they just collected and "Playlist003" tells them nothing. The
        # sequential name stays as the fallback for a delivery that carries
        # no name, and original_name is kept so a rename can be undone.
        juug_name = clean_playlist_name(request.data.get('juug_name'))
        data['name'] = juug_name or f"Playlist{next_number:03d}"
        data['original_name'] = juug_name
        serializer = LibrarySerializer(data=data)
        if serializer.is_valid():
            # User object is foreign key to library table so we include
            serializer.save(username=request.user)
            request.user.pending_song_token = None
            request.user.save(update_fields=['pending_song_token'])
            return Response({"song(s)": "should have added to library", "added": True})
        else:
            print(serializer.errors)
            return Response({"error": 'something didnt parse right'}, status=400)


