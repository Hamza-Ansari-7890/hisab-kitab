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

## Personal expenses and monthly budgets

After deploying the personal expense tracker changes, run
`python -m flask --app app init-db` to create the monthly budget and personal
expense tables. Signed-in users can open **Personal Expenses** from the main
navigation or overview, select a month, set an explicit budget, and record or
delete categorized expenses with routine notes. Monthly budgets never increase
automatically. Expenses are blocked if they would exceed the saved monthly
budget or today's calculated safe daily limit (calculated using India Standard
Time); changing the monthly budget is an explicit user action. The service uses
the server-side TTL cache for
month-scoped summary and expense-log reads and invalidates the affected user's
month after successful writes.

## Udhari and Paisa Vasooli

After deploying the Udhari tracker changes, run
`python -m flask --app app init-db` to create the Udhari entry and repayment
tables. Signed-in users can record money given, add cash or UPI repayments, and
review the complete repayment history. A request closes automatically when it
is fully repaid; closing an outstanding request is not allowed, so unpaid
amounts remain visible in active Paisa Vasooli.

The homepage's Paisa Vasooli total combines pairwise group receivables and open
Udhari balances. Udhari summary, entry history, and the segregated breakdown
use per-user cache-aside keys. New entries, repayments, and closures invalidate
those keys and the homepage summary; existing group-write invalidation also
clears the combined vasooli cache for every affected group member.

## Device push notifications

The app sends cheeky web-push alerts for group splits and joins, settlements,
Udhari entries, blocked budget overruns, and monthly vasooli reminders. Users
enable notifications separately on each browser/device from the navigation
menu. On iPhone and iPad, first install Hisab Kitab from Safari using **Share →
Add to Home Screen**, then enable notifications from the installed app (iOS
16.4 or newer).

Install dependencies and generate a VAPID key pair locally:

```powershell
python -m pip install -r requirements.txt
python -c "from base64 import urlsafe_b64encode; from cryptography.hazmat.primitives import serialization; from py_vapid import Vapid; key=Vapid(); key.generate_keys(); private=key.private_key.private_numbers().private_value.to_bytes(32, 'big'); public=key.public_key.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint); print('VAPID_PRIVATE_KEY='+urlsafe_b64encode(private).decode().rstrip('=')); print('VAPID_PUBLIC_KEY='+urlsafe_b64encode(public).decode().rstrip('='))"
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

Set the generated values as `VAPID_PRIVATE_KEY`, `VAPID_PUBLIC_KEY`, and
`CRON_SECRET` environment variables in Render (and `VAPID_SUBJECT`, such as
`mailto:admin@example.com`). Keep the private key and cron secret only in
server environment settings; only the public key is sent to the browser. The
monthly scheduler should `POST /api/push/monthly-vasooli` with the
`X-Cron-Key: <CRON_SECRET>` header. Monthly digest claims are stored per user
and month so retries do not duplicate delivered reminders; failed attempts
can be retried. Expired push endpoints (`404`/`410`) are removed automatically.

Run `python -m flask --app app init-db` after deployment. It removes the
obsolete in-app notification tables and creates the device subscription and
monthly digest tables without changing group, expense, or Udhari data.

## GitHub push checklist

Before pushing, confirm the intended branch and review the staged file list.
Local `.env` files, virtual environments, bytecode, and temporary files are
ignored. Never stage credentials or production data.

```powershell
git status
git diff --check
git add -A
git diff --cached --name-only
# Review the staged file list before committing.
git commit -m "Add meme notifications and monthly vasooli digest"
git push origin HEAD
```

Deployments must set `SECRET_KEY` and the database connection values as
environment variables. Run the `init-db` command after deploying schema
changes; it creates missing tables without deleting existing data.
