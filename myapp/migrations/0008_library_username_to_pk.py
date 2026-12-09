"""Retarget Library.username from the user's username to the user's pk.

A direct AlterField cannot do this: the column goes from varchar (holding a
username) to bigint (holding an id), and Postgres will not cast that
automatically. So add a parallel column, backfill it, drop the old one, and
move the name across — which keeps the field called `username`, so no query
or serializer elsewhere has to change.
"""
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


def forwards(apps, schema_editor):
    Library = apps.get_model('myapp', 'Library')
    User = apps.get_model('myapp', 'User')
    ids = {u: pk for u, pk in User.objects.values_list('username', 'pk')}
    orphaned = []
    for lib in Library.objects.all().iterator():
        pk = ids.get(lib.username_id)
        if pk is None:
            # The old foreign key made this impossible, so reaching here means
            # the constraint was already bypassed somehow. Report rather than
            # drop the row silently or fail the whole migration.
            orphaned.append((lib.pk, lib.username_id))
            continue
        lib.owner_id = pk
        lib.save(update_fields=['owner'])
    if orphaned:
        print(f'\n  WARNING: {len(orphaned)} library row(s) referenced a username '
              f'with no user and were left unassigned: {orphaned[:10]}')


def backwards(apps, schema_editor):
    # Reverse order puts us here with `owner` holding the pks and the
    # re-added `username` column empty, so the copy goes the other way.
    Library = apps.get_model('myapp', 'Library')
    User = apps.get_model('myapp', 'User')
    names = {pk: u for u, pk in User.objects.values_list('username', 'pk')}
    for lib in Library.objects.all().iterator():
        lib.username_id = names.get(lib.owner_id)
        lib.save(update_fields=['username'])


class Migration(migrations.Migration):

    dependencies = [
        ('myapp', '0007_user_user_email_upper_idx'),
    ]

    operations = [
        # Order matters for the reverse path. Django undoes a migration from
        # the bottom up, so making the old field nullable FIRST means the
        # reverse sequence re-adds it nullable, lets RunPython refill it, and
        # only then restores NOT NULL. Putting this op last instead made
        # reversal die on "NOT NULL constraint failed" every time.
        migrations.AlterField(
            model_name='library',
            name='username',
            field=models.ForeignKey(
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                to=settings.AUTH_USER_MODEL,
                to_field='username',
            ),
        ),
        migrations.AddField(
            model_name='library',
            name='owner',
            field=models.ForeignKey(
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name='+',
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.RunPython(forwards, backwards),
        migrations.RemoveField(model_name='library', name='username'),
        migrations.RenameField(model_name='library', old_name='owner', new_name='username'),
        migrations.AlterField(
            model_name='library',
            name='username',
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                to=settings.AUTH_USER_MODEL,
            ),
        ),
    ]
