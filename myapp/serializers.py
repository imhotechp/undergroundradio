# serializers.py
from rest_framework import serializers
from myapp.models import User, Song, Library
import re
import secrets
from django.db import IntegrityError, transaction
from django.contrib.auth import get_user_model
User = get_user_model()
EMAIL_RE = r"^[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9.-]+$"


#. Turns an email into a username, because AbstractUser requires a unique one
#. and a fan redeeming a download card has no reason to care what it is. They
#. can change it later from the account page; this only has to be valid
#. (3-20 chars, ^\w+$) and free.
def username_from_email(email):
    base = re.sub(r'\W+', '', email.split('@', 1)[0].lower())[:20]
    if len(base) < 3:
        #. 'a@x.com' or an all-punctuation local part would both fail the
        #. 3-char floor, so pad rather than reject an otherwise fine address.
        base = (base + 'fan')[:20]
    candidate = base
    n = 0
    while User.objects.filter(username=candidate).exists():
        n += 1
        suffix = str(n)
        candidate = base[:20 - len(suffix)] + suffix
    return candidate


#. Signup. Email is the only field a caller must supply.
#.
#. This endpoint is almost always reached from a mp3juug.com download card
#. (/musicv2?token=...), where every extra box is a fan deciding whether the
#. song is worth the trouble. It used to demand a username, an 8-char
#. password, an email and a 10-digit phone number before handing over music
#. they had already paid for. Now:
#.
#.   - email is required, and must not already have an account;
#.   - password is optional — without one the account gets an unusable
#.     password and signs in via the emailed link from /password-reset/,
#.     which sets the first one (see PasswordResetConfirmView);
#.   - username is optional and derived from the email when absent;
#.   - phone_number is optional, and was never read by anything except the
#.     account page, which already renders "Not set" for an empty one.
#.
#. Every rule lives in validate(), and none of them are declared on the
#. fields. That is deliberate: a field-level failure makes DRF skip validate()
#. altogether, so an EmailField here meant a caller who got their email AND
#. their password wrong was told only about the email, fixed it, submitted
#. again, and only then heard about the password. Doing the work in one place
#. keeps the promise this serializer was already trying to make — every bad
#. field reported at once, each under its own box.
class AccountSerializer(serializers.ModelSerializer):
    username = serializers.CharField(required=False, allow_blank=True)
    password = serializers.CharField(write_only=True, required=False, allow_blank=True)
    email = serializers.CharField(required=False, allow_blank=True)
    phone_number = serializers.CharField(required=False, allow_blank=True)

    class Meta:
        model = User
        fields = (
            'username',
            'password',
            'email',
            'phone_number',
        )

    #. validates input, attaching each failure to its own field (not a single
    #. generic non-field error) so the caller can tell the user exactly which
    #. box is wrong instead of them guessing, and collects every failing
    #. field at once instead of stopping at the first one found.
    def validate(self, data):
        email = (data.get('email') or '').strip().lower()
        username = (data.get('username') or '').strip().lower()
        password = (data.get('password') or '').strip()
        phone_number = (data.get('phone_number') or '').strip()

        errors = {}

        if not email:
            errors['email'] = 'Enter your email address.'
        elif not re.match(EMAIL_RE, email):
            errors['email'] = 'Enter a valid email address.'
        elif User.objects.filter(email__iexact=email).exists():
            #. Deliberately explicit, and a deliberate trade: it tells an
            #. unauthenticated caller that an address is registered. Every
            #. signup form that enforces uniqueness leaks the same fact, and
            #. the alternative here is worse than the leak — a fan holding a
            #. card they already paid for, stuck on an error they can't act
            #. on. AccountView turns this into "log in instead".
            errors['email'] = 'That email already has an account.'

        #. Only checked when given: blank means "derive one".
        if username:
            if len(username) < 3 or len(username) > 20:
                errors['username'] = 'Username must be between 3 and 20 characters.'
            elif not re.match(r"^\w+$", username):
                errors['username'] = (
                    'Only letters, numbers, and underscores are allowed in username.'
                )

        #. Only checked when given: blank means "no password, sign in by email".
        if password:
            if len(password) < 8:
                errors['password'] = 'Password must be at least 8 characters long.'
            elif not re.match(r"^[a-zA-Z0-9_!@#$]+$", password):
                errors['password'] = (
                    'Only letters, numbers, and these special characters "_!@#$" '
                    'are allowed in password.'
                )

        if phone_number and not re.match(r"^\d{10}$", phone_number):
            errors['phone_number'] = 'Enter a valid 10-digit US phone number.'

        if errors:
            raise serializers.ValidationError(errors)

        data['email'] = email
        data['username'] = username
        data['password'] = password
        data['phone_number'] = phone_number
        return data

    # create user
    def create(self, validated_data):
        password = validated_data.pop('password', '')
        phone_number = validated_data.pop('phone_number', '')
        chosen = validated_data.pop('username', '')
        email = validated_data['email']

        #. A derived username can collide with one taken between the
        #. availability check in username_from_email and this insert, so retry
        #. with a random suffix. A username the caller actually typed is not
        #. retried — they chose it, and AccountView turns the IntegrityError
        #. into "that username is already taken" so they can pick another.
        for attempt in range(5):
            if chosen:
                username = chosen
            elif attempt == 0:
                username = username_from_email(email)
            else:
                username = f"{username_from_email(email)[:16]}{secrets.token_hex(2)}"
            try:
                #. Savepoint per attempt: an IntegrityError poisons the
                #. surrounding transaction otherwise, and the next insert
                #. would fail for that reason instead of being retried.
                with transaction.atomic():
                    return User.objects.create_user(
                        username=username,
                        email=email,
                        #. None, not '', so MeView reports it the same way as
                        #. an account that never had one.
                        phone_number=phone_number or None,
                        #. create_user(password=None) calls
                        #. set_unusable_password(), which is what makes the
                        #. emailed-link path the only way in.
                        password=password or None,
                    )
            except IntegrityError:
                if chosen:
                    raise
        raise IntegrityError('could not allocate a username')


class LoginSerializer(serializers.Serializer):
        username = serializers.CharField(min_length=3, max_length=20)
        password = serializers.CharField(
            min_length=8,
            write_only=True
        )

class SongSerializer(serializers.ModelSerializer):
    song = serializers.CharField(required=True, min_length=1)
    artist_name = serializers.CharField(required=True, min_length=1)
    email = serializers.CharField(required=True)
    producer = serializers.CharField(required=False)
    lyrics = serializers.CharField(required=False)
    duration = serializers.DurationField(required=False)
    coverArt = serializers.CharField(required=False, allow_blank=True, default='')
    url = serializers.CharField(required=False, allow_blank=True, default='')
    plays = serializers.IntegerField(required=False)
    nft_status = serializers.BooleanField(default=False)
    media_type = serializers.ChoiceField(choices=['audio', 'video'], required=False, default='audio')
    hls_url = serializers.CharField(required=False, allow_blank=True, default='')

    class Meta:
        model = Song
        fields = (
            'song',
            'artist_name',
            'email',
            'coverArt',
            'url',
            'producer',
            'lyrics',
            'duration',
            'plays',
            'nft_status',
            'media_type',
            'hls_url',
            )

        
class LibrarySerializer(serializers.ModelSerializer):
    class Meta:
        model = Library
        fields = '__all__'
        # LibraryView always sets this from request.user (never trusts
        # client input, for auth reasons) — but as a required field it was
        # rejecting every request that didn't also supply it, which is every
        # request, since callers have no reason to send it.
        #
        # read_only, not merely optional: mp3juug's delivery payload DOES
        # carry a `username` string, and once Library.username became a
        # foreign key to the pk (migration 0008) that string stopped
        # validating — "Incorrect type. Expected pk value, received str." —
        # so every redemption came back 400 "something didnt parse right".
        # read_only drops it from input entirely, which matches what the
        # comment above always claimed: the view's save() override is the
        # only thing that sets it.
        extra_kwargs = {
            'username': {'read_only': True},
        }