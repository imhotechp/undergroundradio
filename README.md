# Deploying to undergroundradio.us

Single VPS (`72.61.75.183`) running both the Next.js frontend and the Django
backend, fronted by nginx on one domain with path-based routing:

- `https://undergroundradio.us/`     → Next.js (port 3000)
- `https://undergroundradio.us/api/` → Django (port 8000), `/api` prefix stripped

Same origin means **no CORS is needed for real traffic** — `ug_radio_ux/.env.production`
already points the frontend at the relative path `/api`.

None of this was run for you — it needs real access to your registrar and server
that I don't have. This is the exact sequence to run yourself.

## 1. DNS (at your registrar)

Point both of these at `72.61.75.183`:
- `undergroundradio.us` → A record → `72.61.75.183`
- `www.undergroundradio.us` → A record → `72.61.75.183`

## 2. On the server: get the code + dependencies

```bash
git clone <your repo url> /opt/undergroundradio   # or git pull if already cloned
cd /opt/undergroundradio/undergroundradio

python3 -m venv /opt/undergroundradio/venv
/opt/undergroundradio/venv/bin/pip install -r requirements.txt

cd ug_radio_ux
npm ci
npm run build   # picks up .env.production (NEXT_PUBLIC_API_BASE_URL=/api) automatically
```

`.env.production` is tracked and holds only values shared by every install, so
leave it alone. Anything specific to this machine goes in an untracked
`ug_radio_ux/.env.production.local`, which Next.js loads at higher precedence:

```bash
cat > ug_radio_ux/.env.production.local <<'ENV'
NEXT_PUBLIC_SENTRY_DSN=https://...ingest.sentry.io/...
ENV
```

Editing the tracked file on the server instead is what makes a later `git pull`
abort with "local changes would be overwritten by merge". Both are read at
**build** time, not run time — `NEXT_PUBLIC_*` values are compiled into the
bundle, so changing either one needs `npm run build` again, not just a restart.

## 3. Confirm the RS256 JWT keys exist

`settings.py` expects real keys at `/srv/mp3private.key` and `/srv/mp3public.key`
by default (not the throwaway dev keypair under `keys/` used for local testing —
that one never leaves your machine). If they're not already on this server:

```bash
openssl genrsa -out /srv/mp3private.key 2048
openssl rsa -in /srv/mp3private.key -pubout -out /srv/mp3public.key
sudo chmod 600 /srv/mp3private.key
```

## 4. Database migration — READ THIS FIRST

`myapp/migrations/0001_initial.py` was regenerated this session to match the
current models (`Song.song`/`producer`/`coverArt`, `Library.username`). Per what
you told me earlier, the **real Neon database already has this schema** — the old
migration file just hadn't caught up as a record.

That means: **do not blindly run `python manage.py migrate`** against production
without checking first, or Django may try to `CREATE TABLE` on tables that already
exist.

```bash
cd /opt/undergroundradio/undergroundradio
/opt/undergroundradio/venv/bin/python manage.py showmigrations myapp
```

- If `myapp.0001_initial` shows as **already applied** (`[X]`) — you're done, skip to step 5.
- If it shows as **unapplied** (`[ ]`) but the tables already exist with the current
  column names — mark it applied without touching the schema:
  ```bash
  /opt/undergroundradio/venv/bin/python manage.py migrate myapp 0001 --fake
  ```
- If you're not sure which case you're in, stop and inspect the actual table
  columns (`\d myapp_song` in `psql`) before running anything.

## 5. Systemd services

```bash
sudo cp deploy/systemd/undergroundradio-backend.service /etc/systemd/system/
sudo cp deploy/systemd/undergroundradio-frontend.service /etc/systemd/system/
```

Edit both files first — replace the placeholder `WorkingDirectory`/`ExecStart`
paths with the real clone/venv locations, and in the backend unit replace
`DJANGO_SECRET_KEY=REPLACE_WITH_A_REAL_SECRET_NEVER_COMMITTED` with a real
generated secret (`python -c "import secrets; print(secrets.token_urlsafe(50))"`).
**Do not put that secret in the tracked `.env` file** — it stays in the systemd
unit (or another untracked env file) only.

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now undergroundradio-backend undergroundradio-frontend
sudo systemctl status undergroundradio-backend undergroundradio-frontend
```

## 6. nginx + HTTPS

```bash
sudo cp deploy/nginx/undergroundradio.conf /etc/nginx/sites-available/undergroundradio.conf
sudo ln -s /etc/nginx/sites-available/undergroundradio.conf /etc/nginx/sites-enabled/
sudo nginx -t && sudo systemctl reload nginx

sudo certbot --nginx -d undergroundradio.us -d www.undergroundradio.us
```

certbot rewrites the nginx config in place to add the HTTPS server block + HTTP→HTTPS redirect.

## 7. Verify

```bash
curl -I https://undergroundradio.us/
curl -X POST https://undergroundradio.us/api/login/ \
  -H "Content-Type: application/json" \
  -d '{"username":"<real user>","password":"<real password>"}'
```

The first should return the Next.js page; the second should return real
`access`/`refresh` tokens (or a 401 for bad credentials — either means routing
is working).

## Running the backend tests

```sh
NEON_HOST= \
DJANGO_SECRET_KEY=test-only \
JWT_PRIVATE_KEY_PATH=/tmp/test_jwt_private.key \
JWT_PUBLIC_KEY_PATH=/tmp/test_jwt_public.key \
  ./manage.py test myapp.tests
```

Three things in there are load-bearing:

- **`myapp.tests`, not `myapp`.** Passing the app label puts `myapp/` on
  `sys.path`, where `myapp/jwt.py` shadows **PyJWT** — simplejwt's
  `from jwt import ExpiredSignatureError` then resolves to that file and every
  token issue dies as a 500. Nothing imports `myapp/jwt.py` (it's a leftover
  `test_decode` scratch helper); deleting it would remove the trap for good.
- **`NEON_HOST=`** forces the SQLite branch in `settings.py`. `load_dotenv()`
  does not override a variable that is already set, so this beats
  `ug_radio_django/.env` and the real Neon database is never touched. Without
  it the run creates and drops a `test_*` database on production Postgres.
- **Throwaway RS256 keys**, since `SIMPLE_JWT` reads real ones from `/srv` at
  import:
  ```sh
  openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:2048 -out /tmp/test_jwt_private.key
  openssl rsa -in /tmp/test_jwt_private.key -pubout -out /tmp/test_jwt_public.key
  ```

`myapp/tests.py` covers signup, sign-in and recovery: that an email alone
creates an account, that such an account cannot be logged into with anything,
that the emailed link is a working way in, and that every pre-existing rule
(username/password/phone validation, the download-token hand-off, the generic
401) still holds. The endpoints are throttled to 10/min per IP and
`ScopedRateThrottle` counts in a cache the test runner never resets, so the
base class clears it per test — without that the eleventh request in the file
starts returning 429 and later tests fail for reasons unrelated to what they
check.

## Confirming the email index is actually used

Signup, login and password-reset all look an account up by email. Migration
0007 adds an expression index for it, because `email__iexact` compiles on
Postgres to `UPPER("email"::text) = UPPER(%s)` and a plain index on the column
cannot serve that. Whether the planner picks it can only be answered on the
real table:

```sh
./manage.py shell -c "
from django.db import connection
with connection.cursor() as c:
    c.execute(\"EXPLAIN ANALYZE SELECT id FROM myapp_user WHERE UPPER(email::text) = UPPER('someone@example.com')\")
    for row in c.fetchall(): print(row[0])
"
```

(`dbshell` passes unrecognized arguments through to `psql`, so its `-c` has to
be written `dbshell -- -c "..."`. Going through `shell` avoids needing the
`psql` binary on the box at all.)

Want to see `Index Scan using user_email_upper_idx`. A `Seq Scan` means the
expressions didn't match after all and every login by email is reading the
whole table — say so rather than assuming it's fine, since the test suite runs
on SQLite, where `iexact` becomes `LIKE ... ESCAPE` and proves nothing about
production.

On a small table Postgres may choose a seq scan simply because it is cheaper;
that is not a failure. `SET enable_seqscan = off;` first if you want to force
the question.

While you are in there, check whether any address has more than one account —
it decides whether the DB-level `unique` on email is safe to add:

```sh
./manage.py shell -c "
from django.db.models import Count
from django.db.models.functions import Lower
from myapp.models import User
for r in User.objects.annotate(e=Lower('email')).values('e').annotate(n=Count('id')).filter(n__gt=1):
    print(r)
"
```

Nothing printed means the constraint can go on. Rows mean they need merging
first, and that logging in with that address costs one password hash per
account on it (capped at five, see `MAX_ACCOUNTS_PER_EMAIL`).

## Load testing

`deploy/k6/load-test.js` covers the read-heavy authenticated endpoints —
`/me/`, `/playlists/`, `/ground/` — and deliberately logs in once in `setup()`
because `LoginView`/`AccountView` are throttled to 10/min per IP.

So it does not exercise the auth endpoints at all, which is where the email
lookup now lives. Re-running it after a deploy is a cheap regression check on
the read path and nothing more; the email-lookup question is settled by the
EXPLAIN above, not by requests per second. A load test would show you the
symptom, one query shows you the cause.

If you do want the auth endpoints under load, the script needs distinct source
IPs (or a raised throttle) and a pool of distinct accounts — logging in
repeatedly as one user from one IP just measures the throttle.

## Also worth doing before going live (flagged earlier, not fixed here)

- `ug_radio_django/.env` is committed to git with a real Neon Postgres password,
  and `myapp/db.py` has a hardcoded MongoDB credential committed across several
  commits — rotate both and stop tracking `.env` going forward.
