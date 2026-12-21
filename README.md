# Freight Dispatch Tracker

A small web app where a dispatcher assigns freight shipments and drivers record each one's progress from their phone: pickup, in transit, delivery and delay reports. Every change lands in a shipment history that can't be edited afterward. I'm building it as my computer science capstone, using Django and PostgreSQL.

This repository is the first working prototype. The driver side works from sign in through delivery. The dispatcher side is a read only list for now.

![Driver's shipment list on a phone](docs/screenshots/driver-list-phone.png)

## What works now

- **Sign in by role.** Dispatchers and drivers sign in with a username and password. Usernames are case insensitive, and passwords need at least 12 characters. A session ends after 30 minutes without activity, and the session cookie is HttpOnly and SameSite=Lax (and Secure whenever debug mode is off).
- **My shipments.** A driver sees only the shipments currently assigned to them, with locations, scheduled pickup and delivery times, status and latest update, ordered by scheduled delivery and then shipment number, 25 per page. A driver with nothing assigned sees an empty state instead of a blank page.
- **One next step at a time.** The detail page shows the shipment, its current driver and its full history. The driver gets one button for the next status (Planned to Picked Up to In Transit to Delivered) and can't skip a step or go backward.
- **Delay reports.** A driver can file a delay note of 1 to 500 characters (trimmed) at any status before delivery. The status stays the same.
- **Safe saves.** If two saves start from the same version of a shipment, the first one wins and the second gets a conflict page with a reload link instead of quietly overwriting it. Any delay note the driver typed stays in the form. A double tap or a retried request saves only once, and a database failure shows a plain error saying nothing was saved.
- **Append only history.** Every change writes a history event with who made it, when, and the old and new values. PostgreSQL triggers refuse any UPDATE or DELETE on the history and token tables, so even a bulk query can't rewrite the record.
- **Database outages.** When PostgreSQL is down, each connection attempt gives up after 3 seconds and the driver gets a plain page that says to check the shipment before resending an update. `/healthz` answers 200 while the app can reach its database and 503 when it can't, so a monitor can watch it.
- **Central Time display.** Times are stored in UTC and shown in America/Chicago with CST or CDT, so the label is correct on both sides of a daylight saving change.
- **Dispatcher list.** A dispatcher sees every shipment with its status, driver and latest update, and can open any shipment's history.

| Saved update | Stale form after someone else saved | Full history |
| --- | --- | --- |
| ![Pickup saved](docs/screenshots/pickup-saved-phone.png) | ![Conflict page](docs/screenshots/conflict-phone.png) | ![History on desktop](docs/screenshots/history-desktop.png) |

![Dispatcher's read only list of every shipment](docs/screenshots/dispatcher-list-desktop.png)

## How a driver update is saved

All shipment changes go through `shipments/services.py`. A driver update runs in one database transaction in this order:

1. Lock the shipment row with `SELECT ... FOR UPDATE`, so two saves on the same shipment take turns.
2. Check that the driver is active and currently assigned. Anyone else gets a 404, which doesn't reveal whether the shipment exists.
3. Look up the form's submission token. Each form carries a fresh UUID. If that token already saved a change with the same content, return the saved result instead of saving again. If it saved something different, refuse it. This happens before the version check on purpose, because a retry still carries the version that was current when it was first sent.
4. Compare the form's record version with the row. A mismatch means someone else saved first, so the page returns HTTP 409 and changes nothing.
5. Apply the rule in `shipments/rules.py`, which is plain Python with no database code.
6. Write the new status, the incremented version, the history event and the token together. If any of those fails, none of them are kept.

## What isn't built yet

These are planned for the next milestones and are not in this prototype:

- Dispatcher screens to create and deactivate accounts, create, search and correct shipments, and assign or reassign drivers. For now the `seed_demo` command creates demo data through the same services the pages use.
- The dispatcher dashboard with counts by status and late shipments.
- Deployment. The app has run behind Waitress with debug off on one computer, but it has never been hosted.

## Run it locally

You need Python 3.10 or newer and PostgreSQL 14 or newer. The project is tested on Python 3.13, with PostgreSQL 17 in CI and PostgreSQL 18 locally.

These commands are for PowerShell on Windows. On macOS or Linux, activate with `source .venv/bin/activate` and set variables with `export NAME=value`. The Windows steps were last followed from a fresh clone on December 7, 2026: the demo data loaded, the sign in page loaded and all 70 tests passed.

```powershell
git clone https://github.com/T92T1914/freight-dispatch-tracker.git
cd freight-dispatch-tracker
py -3.13 -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

Create an empty database, then point the app at it. Use your own PostgreSQL user and password. `createdb` comes with PostgreSQL, but on Windows it may not be on the PATH, so the command below calls it from PostgreSQL's `bin` folder. Change `18` in that path to the version you installed.

```powershell
$pg = "C:\Program Files\PostgreSQL\18\bin"
& "$pg\createdb.exe" -U postgres freight_dispatch
$env:DJANGO_DEBUG = "1"
$env:DB_USER = "postgres"
$env:DB_PASSWORD = "your postgres password"
python manage.py migrate
python manage.py seed_demo --password "pick a demo password"
python manage.py runserver
```

The demo password has to pass the same rules as any password: at least 12 characters, not a common password and not all numbers.

Open http://127.0.0.1:8000/ and sign in as `drew_driver` (a driver with three shipments), `riley_driver`, or `dana_dispatch` (the dispatcher), using the demo password you picked. All of the people, companies and loads in the demo data are made up.

### Settings

| Variable | Default | Purpose |
| --- | --- | --- |
| `DJANGO_DEBUG` | off | Set to `1` for local development. |
| `DJANGO_SECRET_KEY` | none | Required whenever debug is off. |
| `DJANGO_ALLOWED_HOSTS` | `localhost,127.0.0.1` | Comma separated host names. |
| `DJANGO_CSRF_TRUSTED_ORIGINS` | empty | Comma separated outside addresses, such as `https://dispatch.example.com`. Needed when a proxy changes the host name. |
| `DJANGO_BEHIND_HTTPS_PROXY` | off | Set to `1` only behind a proxy that removes `X-Forwarded-Proto` from incoming requests and sets it itself. Without such a proxy, anyone could send that header. |
| `DJANGO_SECURE_COOKIES` | on when debug is off | Marks the session and CSRF cookies Secure. |
| `DB_NAME` | `freight_dispatch` | PostgreSQL database name. |
| `DB_USER` | `postgres` | PostgreSQL user. |
| `DB_PASSWORD` | empty | PostgreSQL password. |
| `DB_HOST` | `localhost` | PostgreSQL host. On Windows, `127.0.0.1` halves the wait during an outage, because `localhost` is tried at two addresses. |
| `DB_PORT` | `5432` | PostgreSQL port. |

### Run it with debug off

This is how a server would run the app. Django doesn't serve CSS with debug off, so `collectstatic` copies the files into `staticfiles/` and WhiteNoise serves them from there. Waitress is the web server, and it runs on Windows and Linux.

```powershell
$env:DJANGO_DEBUG = "0"
$env:DJANGO_SECRET_KEY = "a long random value"
$env:DJANGO_SECURE_COOKIES = "0"
$env:DB_HOST = "127.0.0.1"
python manage.py collectstatic --noinput
waitress-serve --listen=127.0.0.1:8000 config.wsgi:application
```

`DJANGO_SECURE_COOKIES` is `0` here only because this is plain HTTP on one computer. Leave it unset anywhere else. Errors and refused requests are logged to the server window.

## Tests

```powershell
python manage.py test
```

One command runs all 83 tests. They cover the status rules, the save service (retries, conflicts, access checks and a forced failure halfway through a save that must roll back completely), the database triggers, every page and its error codes, CSRF enforcement, sign in, sign out and session expiry, the password rules, paging, and Central Time labels in winter and summer. `config/tests.py` covers running with debug off: a database that doesn't answer, the health check, the crash log, the CSS and signing in through an HTTPS proxy.

The tests provoke errors on purpose, so 4xx and 5xx log lines during the run are expected. So is a WhiteNoise warning about a missing `staticfiles` folder if `collectstatic` hasn't run.

[docs/traceability.md](docs/traceability.md) maps each requirement in the specification to the tests that cover it, and marks which requirements aren't built yet.

`shipments/test_concurrency.py` starts real concurrent saves in separate threads against PostgreSQL. It checks that two saves from the same version produce exactly one success and one conflict, and that the same submission sent twice at once saves once. With the row lock removed from the service, two of those three tests fail, so they exercise the lock and not only the happy path.

GitHub Actions runs the same command on every pull request against PostgreSQL 17, after checking that the models and migrations match.

## Project layout

```
config/       Settings, addresses and the tests for running with debug off
accounts/     User model with the dispatcher and driver roles, and the health check
shipments/
  rules.py      Status rules, no database code
  services.py   Every change to a shipment, one transaction each
  models.py     Shipment, Assignment, HistoryEvent, SubmissionToken
  views.py      Driver and dispatcher pages
  management/commands/seed_demo.py
  test_*.py and tests.py
templates/    Server rendered pages using Bootstrap 5.3
static/css/   A few additions to Bootstrap, including 44 px touch targets
```
