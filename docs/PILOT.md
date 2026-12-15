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

**2. HTTPS in front.** The web app listens on port 8000 inside the stack and
publishes nothing on the server, so it never clashes with other apps.

- *Dokploy (or Coolify):* add a domain to the `web` service, port 8000, with HTTPS.
  The platform's proxy gets the certificate and reaches the container directly.
- *A proxy on the same server:* copy `docker-compose.override.example.yml` to
  `docker-compose.override.yml`, which publishes it on `127.0.0.1:8000` (change the
  port if it's taken), and point the proxy there. With Caddy, the whole config is:

      post.example.org {
          reverse_proxy 127.0.0.1:8000
      }

The proxy must pass `X-Forwarded-Proto` (Traefik, Caddy and nginx's usual setups do),
or every page redirects to itself. Apps connect to `PUBLIC_URL`, so it has to be
reachable from where Pavilion and Town Hall run.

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

Post Office doesn't back itself up: use your host's backups for the `db` service's
PostgreSQL (Dokploy has scheduled database backups in its UI). Everything that
matters is there: people, consent records, lists, templates, campaigns. Uploaded
images are in the `media` volume. A restored database only works with the same
`ENCRYPTION_KEY`, so keep a copy of it outside the server too.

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
