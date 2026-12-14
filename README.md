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

## Meme notifications

Run `python -m flask --app app init-db` after deployment to create the
notification and tone-preference tables. Signed-in users can review all, unread,
or monthly vasooli updates from the notification bell and choose a saved Clean
/ Veg or Cheeky tone. Group split, membership, and settlement changes, Udhari
entries and repayments, and blocked budget overruns generate notifications.
The homepage creates at most one monthly vasooli digest per user and month;
database uniqueness keeps this idempotent across worker restarts. Notification
feeds and unread counts use the server-side TTL cache, invalidated when an
alert is created, read, or the user's tone changes.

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
