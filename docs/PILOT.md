# Running a pilot

What to do before Post Office goes on a server for a pilot (one organization, a few
hundred people), and what to keep an eye on while it runs. The install itself is in
the README ("Install with Docker").

## Before you start

**1. Keys.** Copy `.env.example` to `.env` and fill in:

- `SECRET_KEY`: a long random string (32 characters or more).
- `ENCRYPTION_KEY`: generate it with the command in `.env.example`. It encrypts the
  saved mail passwords, bot tokens and building keys. **Keep a copy outside the
  server** (a password manager): a restored backup without it can't send anything,
  and every building would have to connect again.
- `PUBLIC_URL`: the `https://` address people will use. An https address is what
  turns on production mode: Post Office refuses to start without the two keys, sends
  http to https, marks its cookies https-only, sends HSTS and accepts only that host
  name (set `ALLOWED_HOSTS` to add more).

**2. HTTPS in front.** `docker compose` publishes the web app on `127.0.0.1:8000`
only. Put a proxy that gets a certificate in front of it. With Caddy, the whole
config is:

    post.example.org {
        reverse_proxy 127.0.0.1:8000
    }

The proxy must pass `X-Forwarded-Proto` (Caddy and nginx's usual setups do), or every
page redirects to itself. Apps connect to `PUBLIC_URL`, so it has to be reachable
from where Pavilion and Town Hall run.

**3. Sending email.**

- *Gmail* (simplest): an app password (README). A personal account sends about 500
  emails a day, Google Workspace about 2,000; set the sender's daily limit a little
  under that and the rest waits for the next day. Bounce notices are read from the
  same inbox with the same app password.
- *Your own domain* (another mail server): publish SPF and DKIM for it and a DMARC
  record, or mail lands in spam. Fill in the sender's "Inbox server for bounces" so
  Post Office can tell which emails didn't arrive.
- Port 587 is blocked on some networks; Post Office tries 465 by itself.

**4. Telegram** (optional): `TELEGRAM_MODE=webhook` once `PUBLIC_URL` is reachable
over https; `polling` works anywhere.

## Backups

Everything that matters is in PostgreSQL: people, consent records, lists, templates,
campaigns. Uploaded images are in the `media` volume. A nightly dump is enough for a
pilot. From the folder with `docker-compose.yml`, in the server's crontab:

    15 3 * * * cd /srv/post-office && docker compose exec -T db pg_dump -U postoffice postoffice | gzip > backups/postoffice-$(date +\%F).sql.gz

Copy `backups/` off the server now and then, and delete old ones. To restore into a
fresh install (same `.env`, so the same `ENCRYPTION_KEY`):

    docker compose up -d db
    gunzip -c backups/postoffice-2026-12-15.sql.gz | docker compose exec -T db psql -U postoffice postoffice
    docker compose up -d

Try a restore once before the pilot starts.

## Upgrading

    git pull
    docker compose build
    docker compose up -d

The web container runs the migrations when it starts. Release notes are in
`CHANGELOG.md`; a version whose notes say BREAKING CHANGE needs the step they name.

## While it runs

- **Outbox** (with the Failed filter): anything that didn't go out, and why.
- **Channels**: each sender's "Bounces" line says when its inbox was last read and
  whether that worked. "The inbox did not accept the password" means bounces aren't
  being counted.
- **People** marked bounced get no more email until staff press "Mark email as
  working" on their page.
- `docker compose logs -f worker beat` shows the jobs running: sending every 15
  seconds, scheduled campaigns every 30, bounces every 10 minutes.

## Known limits

- Staff screens are in English; what readers see is in every language that's on.
- Staff sign in with Post Office's own accounts (Gatehouse sign-in isn't built).
- Not yet tried for real: a notification reaching a phone, Telegram, and Town Hall
  connected to a running Post Office.
