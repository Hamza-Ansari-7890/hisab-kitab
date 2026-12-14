# Hisab Kitab

A mobile-first Flask ledger foundation with MySQL-backed registration, sign-in,
and a personalized dashboard, plus shared expense groups and split feeds.

## Setup

1. Create a virtual environment and install dependencies:

   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   python -m pip install -r requirements.txt
   ```

2. Copy `.env.example` to `.env`, set a long random `SECRET_KEY`, and configure
   the MySQL connection values. For example, generate a key with:

   ```powershell
   python -c "import secrets; print(secrets.token_hex(32))"
   ```

3. Ensure the configured MySQL user can create the `hisab_kitab` database and
   initialize its tables:

   ```powershell
   python -m flask --app app init-db
   ```

4. Start the development server:

   ```powershell
   python -m flask --app app run
   ```

Set `SESSION_COOKIE_SECURE=true` when serving the application over HTTPS.
Registration creates a username from the full name when one is not supplied;
users can sign in using that username or their email address.

## Caching and deployment

The dashboard summary and group detail reads are held in a thread-safe,
per-process TTL cache (45 seconds by default; set `CACHE_TTL_SECONDS` to
change it). Successful group, membership, split, settlement, and leave writes
invalidate the affected group and member dashboard caches. Flask's signed
session cookie continues to hold only small authentication, CSRF, and UI
tokens; query results stay on the server.

The in-memory cache is shared between threads in one process, not between
Gunicorn worker processes. Run with one worker (for example,
`gunicorn --workers 1 --threads 4 app:app`) to ensure write invalidations are
immediately visible to every request. With multiple workers, each worker has
an independent cache, so use a shared cache backend before scaling beyond one
worker.

## Progressive Web App

The app includes an installable PWA manifest and Android/iOS/Desktop install
guidance. Serve it over HTTPS (or localhost during development). The service
worker caches only same-origin static assets; all page navigations use the
network and show a friendly offline page only when the network is unavailable.
Authenticated pages, financial data, and form submissions are not cached for
offline use.

## Shared groups

After updating an existing installation, run `python -m flask --app app init-db`
again to create the group, membership, split, and share tables. The command uses
`CREATE TABLE IF NOT EXISTS`, so existing user data is preserved. Signed-in users
can create groups, join with an invite code, and post equal splits in each
group's member-only ledger feed. The same initializer creates the settlement
history table. Settle-up balances net split payments against member shares and
recorded payments; the simplified suggestions match debtors directly with
creditors, while a settlement can be recorded only up to the current suggested
amount. All amounts are displayed in INR. Split creators can edit or delete
their entries. The dashboard totals each user's amounts to pay and receive
across their groups, and groups are categorized by new/solo, unsettled, and
settled status. Leaving is allowed only at an exact zero group balance; both
amounts owed and amounts due to the departing member must be cleared first. The
last active member cannot leave, so the group and its history remain accessible.
