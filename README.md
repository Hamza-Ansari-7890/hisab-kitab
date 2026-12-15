# Hisab Kitab

A mobile-first personal finance application built with Flask, MySQL-compatible
TiDB Cloud, Bootstrap 5, and a Progressive Web App experience.

## Setup

1. Create a virtual environment and install dependencies:

   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   python -m pip install -r requirements.txt
   ```

2. Copy `.env.example` to `.env`, set a long random `SECRET_KEY`, and configure
   the MySQL connection values. Generate a secret with:

   ```powershell
   python -c "import secrets; print(secrets.token_hex(32))"
   ```

3. Initialize the database and start the app:

   ```powershell
   python -m flask --app app init-db
   python -m flask --app app run
   ```

The public registration flow is disabled. Sign in with the existing owner
account provisioned in the database; login accepts its username or email and
password. Set `SESSION_COOKIE_SECURE=true` when serving over HTTPS.

> **Database migration warning:** `init-db` applies `schema.sql`, which drops
> the legacy group and split ledger tables (`settlements`, `split_shares`,
> `group_splits`, `group_members`, `expense_groups`, and `groups_table`). Back
> up any data you need from those tables before running the initializer. User,
> personal expense, budget, Udhari, and push-subscription data is retained.

## Personal finance features

The private homepage summarizes open Udhari receivables and this month's budget
and spending, with side-by-side forms for adding an expense and Udhari entry.
The Personal Expenses (`/expenses`) and Udhari and Paisa Vasooli (`/udhari`)
pages keep the budget editor, category totals, repayment controls, and logs.
Expense entries and repayment history are paginated in 20-item slices.
Expense guard limits, Cash/UPI details, and close-after-repayment behavior are
preserved.

## Caching and deployment

Personal expense summaries are cached by user and month, and their entry pages
by user, month, and page. Udhari summaries, entry pages, and repayment-history
pages are cached by user and page. Successful writes invalidate affected cache
keys. The thread-safe in-memory cache is shared across threads in one process,
not across Gunicorn workers. Use one worker (for example,
`gunicorn --workers 1 --threads 4 app:app`) for immediate invalidation
visibility; use a shared cache backend before scaling to multiple workers.
Flask's signed session cookie contains only authentication and small CSRF/UI
tokens, never database result sets.

## Progressive Web App and health check

The app includes an installable manifest and service worker. Serve over HTTPS
(or localhost during development). Only same-origin static assets are cached;
HTML navigations use the network and show a friendly offline page on network
failure. Authenticated financial pages and form submissions are not cached as
offline data.

`GET` or `HEAD /healthz` returns a lightweight health response. Add `?db=1` to
also run a `SELECT 1` database probe. This endpoint is public for platform
health checks; it does not schedule its own keep-alive requests.

## Device push notifications

Users enable web push separately on each browser/device from the navigation
menu. Alerts cover Udhari entries and repayments, blocked budget overruns, and
the monthly open-Udhari vasooli reminder. On iPhone and iPad, install from
Safari using **Share → Add to Home Screen**, then enable push from the installed
app (iOS/iPadOS 16.4 or newer).

Install dependencies and generate a VAPID key pair locally:

```powershell
python -c "from base64 import urlsafe_b64encode; from cryptography.hazmat.primitives import serialization; from py_vapid import Vapid; key=Vapid(); key.generate_keys(); private=key.private_key.private_numbers().private_value.to_bytes(32, 'big'); public=key.public_key.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint); print('VAPID_PRIVATE_KEY='+urlsafe_b64encode(private).decode().rstrip('=')); print('VAPID_PUBLIC_KEY='+urlsafe_b64encode(public).decode().rstrip('='))"
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

Set `VAPID_PUBLIC_KEY`, `VAPID_PRIVATE_KEY`, `VAPID_SUBJECT`, and
`CRON_SECRET` in the server environment (including Render). Keep the private
VAPID key and cron secret out of source control. Configure an external scheduler
to `POST /api/push/monthly-vasooli` with the `X-Cron-Key` header. The monthly
digest is idempotent per user and month; expired device endpoints are removed
automatically.

Run `python -m flask --app app init-db` after deployment to create required
tables, after reviewing the data-loss warning above.

## Tests

```powershell
python -m unittest discover -s tests
```

## GitHub push checklist

Review changes and ensure local secrets are not staged:

```powershell
git status
git diff --check
git add -A
git diff --cached --name-only
git commit -m "Describe the change"
git push origin HEAD
```
