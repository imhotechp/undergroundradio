from django.contrib.auth.models import AbstractUser
from django.db import models
from django.db.models.functions import Upper
from django.conf import settings

class Song(models.Model):
    song = models.CharField()
    artist_name = models.CharField()
    email = models.CharField()
    producer = models.CharField(null=True, blank=True)
    lyrics = models.CharField(null=True, blank=True)
    duration = models.DurationField(null=True, blank=True)
    coverArt = models.CharField(blank=True)
    url = models.CharField(blank=True)  # playable stream URL (R2 via the public Worker)
    plays = models.IntegerField(null=True, blank=True)
    nft_status = models.BooleanField(null=True, blank=True)
    media_type = models.CharField(
        max_length=10,
        choices=[('audio', 'audio'), ('video', 'video')],
        default='audio',
    )
    # Adaptive-bitrate master playlist URL for a video, set once its
    # VideoTranscodeJob finishes — blank (and irrelevant) for audio, and
    # blank-but-pending for a video whose transcode hasn't finished yet, in
    # which case the player falls back to the raw `url` directly.
    hls_url = models.CharField(blank=True)


class VideoTranscodeJob(models.Model):
    song = models.OneToOneField(Song, on_delete=models.CASCADE, related_name='transcode_job')
    status = models.CharField(
        max_length=10,
        choices=[
            ('pending', 'pending'),
            ('processing', 'processing'),
            ('done', 'done'),
            ('failed', 'failed'),
        ],
        default='pending',
    )
    error = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
class User(AbstractUser):
    phone_number = models.CharField(max_length=20, blank=True, null=True)
    # {bg, fg, navBg, accent} hex colors — empty dict means "no custom theme
    # saved yet", distinct from an explicit reset to defaults
    theme = models.JSONField(default=dict, blank=True)
    # The mp3juug.com ?token=... from this user's most recent signup/login
    # that carried one — LibraryView (/add/) requires this to match before
    # accepting a song, and clears it on success, so redeeming a song into a
    # library requires having actually gone through that token hand-off
    # (once) rather than any authenticated user being able to POST arbitrary
    # song data to their own library at will.
    pending_song_token = models.CharField(max_length=255, blank=True, null=True)

    #. Inherits AbstractUser.Meta rather than replacing it — a bare `class
    #. Meta` drops its verbose_name/verbose_name_plural and shows up as
    #. "Change Meta options on user" in the migration. Django resets
    #. abstract=False on an inherited Meta, so this stays a concrete model.
    class Meta(AbstractUser.Meta):
        #. Signup, login and password-reset all look an account up by email
        #. now, and AbstractUser leaves `email` with no index of any kind.
        #. Django compiles `email__iexact` on Postgres to
        #. `UPPER("email"::text) = UPPER(%s)`, which a plain b-tree index on
        #. the column cannot serve — so without this each of those was a
        #. sequential scan of the whole user table. Logging in used to be an
        #. indexed unique lookup on `username`; letting an email do the same
        #. job is what put a scan on that path, so the index has to match the
        #. expression the ORM actually emits.
        indexes = [
            models.Index(Upper('email'), name='user_email_upper_idx'),
        ]

#. Multiple users can have multiple libraries (like playlists)
class Library(models.Model):
    #. Points at the user's primary key, NOT at `username`. It used to use
    #. to_field='username', which meant the username string was duplicated
    #. into every library row and protected by a foreign key — so renaming an
    #. account that owned a playlist raised "FOREIGN KEY constraint failed",
    #. and AccountView.patch reported that as "That username is already
    #. taken". 141 of 153 accounts owned a library, so renaming was broken for
    #. nearly everyone, with a message that sent them looking for a different
    #. name. The field keeps its name so `filter(username=request.user)` and
    #. `save(username=request.user)` still read naturally; only what the
    #. column stores changed. See migration 0008.
    username = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    name = models.CharField(default='Playlist001')
    #. The juug's name as mp3juug delivered it, kept so a fan who renames a
    #. playlist can put it back. Never written again after creation — `name`
    #. is the mutable one. Blank on playlists created before mp3juug started
    #. sending the name, and on any created without one, in which case there
    #. is nothing to revert to and the UI doesn't offer it.
    original_name = models.CharField(blank=True, default='')
    song = models.ManyToManyField(Song)
    coverArt = models.CharField(blank=True)