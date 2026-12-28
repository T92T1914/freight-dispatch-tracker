# Freight Dispatch Tracker

A small web app where a dispatcher assigns freight shipments and drivers record each one's progress from their phone: pickup, in transit, delivery and delay reports. Every change lands in a shipment history that can't be edited afterward. I built it as my computer science capstone, using Django and PostgreSQL.

![Dispatcher's dashboard with totals, filters and an overdue shipment](docs/screenshots/dashboard-desktop.png)

| My shipments | Saved update | Someone else saved first |
| --- | --- | --- |
| ![Driver's shipment list on a phone](docs/screenshots/driver-list-phone.png) | ![Pickup saved](docs/screenshots/pickup-saved-phone.png) | ![Conflict page](docs/screenshots/conflict-phone.png) |

## What it does

**A dispatcher can**

- See every shipment on a dashboard, search by number or customer, and filter by driver, status and delivery date. The totals count every match, not only the page on screen. Overdue shipments are marked, and the page says when it was read.
- Create a shipment, and correct its customer, locations or times later. The history shows each corrected field with its old and new value.
- Assign a driver, or move an undelivered shipment to another one. The first driver loses access right away.
- Create driver accounts and deactivate them. A deactivated driver is signed out on their next click, and their records stay.

**A driver can**

- See only the shipments currently assigned to them, soonest delivery first.
- Record the next step with one button: Planned, Picked Up, In Transit, Delivered. Steps can't be skipped or undone.
- Report a delay with a note at any point before delivery.

**Behind both**

- **Safe saves.** If two people change the same shipment, the first save wins and the second person sees a conflict page with whatever they typed still in the form. A double tap or a retried request saves once.
- **History that can't be rewritten.** Every change records who made it, when, and the old and new values. PostgreSQL triggers refuse any UPDATE or DELETE on the history, so even a bulk query can't change it. [Here is one with a correction in it.](docs/screenshots/history-desktop.png)
- **Central Time that survives a clock change.** Times are stored in UTC and shown with CST or CDT. A time the clocks skip in March is refused, and one that happens twice in November asks which you mean.
- **Outages that make sense.** When PostgreSQL is down, a page gives up in seconds and says to check the shipment before resending. `/healthz` tells a monitor whether the database answers.

## How a change is saved

All shipment changes go through `shipments/services.py`. Pickup, delay, correction and reassignment all take the same path, in one database transaction:

1. Lock the shipment row with `SELECT ... FOR UPDATE`, so two saves on the same shipment take turns.
2. Check that this person may change it. A driver has to be active and currently assigned. Anyone else gets a 404, which doesn't reveal whether the shipment exists.
3. Look up the form's submission token. Each form carries a fresh UUID. If that token already saved a change with the same content, return the saved result instead of saving again. If it saved something different, refuse it. This happens before the version check on purpose, because a retry still carries the version that was current when it was first sent.
4. Compare the form's record version with the row. A mismatch means someone else saved first, so the page returns HTTP 409 and changes nothing.
5. Apply the rules. The status rules are in `shipments/rules.py`, which is plain Python with no database code.
6. Write the change, the incremented version, the history event and the token together. If any of those fails, none of them are kept.

## Run it locally

### What you need

- Python 3.12 or newer (tested on 3.13)
- PostgreSQL 15 or newer (tested on 17 and 18)
- Git, and a current browser

It uses four Python packages and their dependencies, all pinned in [requirements.txt](requirements.txt). Nothing loads from another site while it runs.

These commands are for PowerShell on Windows. On macOS or Linux, activate with `source .venv/bin/activate`, set variables with `export NAME=value`, and call `createdb` directly.

### 1. Get the code and its packages

```powershell
git clone https://github.com/T92T1914/freight-dispatch-tracker.git
cd freight-dispatch-tracker
py -3.13 -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

Every command after this one has to run in this folder with `(.venv)` showing in the prompt. If PowerShell says it doesn't recognize `pip`, the environment isn't active yet.

### 2. Create the database

Use your own PostgreSQL user and password. On Windows `createdb` may not be on the PATH, so this calls it from PostgreSQL's `bin` folder. Change `18` to the version you installed.

```powershell
$pg = "C:\Program Files\PostgreSQL\18\bin"
& "$pg\createdb.exe" -U postgres freight_dispatch
$env:DJANGO_DEBUG = "1"
$env:DB_USER = "postgres"
$env:DB_PASSWORD = "your postgres password"
python manage.py migrate
```

The `$env:` settings last until you close that window.

### 3. Load the demo and start it

```powershell
python manage.py seed_demo --password "pick a demo password"
python manage.py runserver
```

The password needs at least 12 characters, can't be a common one and can't be all numbers.

Open http://127.0.0.1:8000/ and sign in with that password as:

| Username | Role | What to try |
| --- | --- | --- |
| `dana_dispatch` | Dispatcher | Assign FDT-1006, correct a delivery time, filter by driver |
| `drew_driver` | Driver with three shipments | Record a pickup on FDT-1001, report a delay |
| `riley_driver` | Driver with two shipments | Try to open `/shipments/FDT-1001/`, which belongs to Drew |

All of the people, companies and loads are made up.

With Python, PostgreSQL and Git already installed, these commands took 34 seconds to run on my PC. That was a new folder, a new environment and a new database, with every package downloaded.

### Start with a real dispatcher instead

Skip `seed_demo` and create the first dispatcher. It asks for a password. That person creates the driver accounts from the Drivers page.

```powershell
python manage.py createsuperuser --username first_dispatch --display_name "First Dispatcher" --role dispatcher
```

There is no public sign up page.

## Settings

| Variable | Default | Purpose |
| --- | --- | --- |
| `DJANGO_DEBUG` | off | Set to `1` for local development. |
| `DJANGO_SECRET_KEY` | none | Required whenever debug is off. |
| `DJANGO_ALLOWED_HOSTS` | `localhost,127.0.0.1` | Comma separated host names. |
| `DJANGO_CSRF_TRUSTED_ORIGINS` | empty | Comma separated outside addresses, such as `https://dispatch.example.com`. Needed when a proxy changes the host name. |
| `DJANGO_BEHIND_HTTPS_PROXY` | off | Set to `1` only behind a proxy that removes `X-Forwarded-Proto` from incoming requests and sets it itself. Waitress needs two options as well, shown in [docs/operations.md](docs/operations.md). |
| `DJANGO_SECURE_COOKIES` | on when debug is off | Marks the session and CSRF cookies Secure. |
| `DB_NAME` | `freight_dispatch` | PostgreSQL database name. |
| `DB_USER` | `postgres` | PostgreSQL user. |
| `DB_PASSWORD` | empty | PostgreSQL password. |
| `DB_HOST` | `localhost` | PostgreSQL host. On Windows, `127.0.0.1` halves the wait during an outage, because `localhost` is tried at two addresses. |
| `DB_PORT` | `5432` | PostgreSQL port. |

## Run it with debug off

This is how a server would run the app. Django doesn't serve CSS with debug off, so `collectstatic` copies the files into `staticfiles/` and WhiteNoise serves them from there. Waitress is the web server, and it runs on Windows and Linux.

```powershell
$env:DJANGO_DEBUG = "0"
$env:DJANGO_SECRET_KEY = "a long random value"
$env:DJANGO_SECURE_COOKIES = "0"
$env:DB_HOST = "127.0.0.1"
python manage.py collectstatic --noinput
waitress-serve --listen=127.0.0.1:8000 config.wsgi:application
```

`DB_HOST` is `127.0.0.1` because Windows tries two addresses for `localhost`, which doubles the wait when the database is down. `DJANGO_SECURE_COOKIES` is `0` here only because this is plain HTTP on one computer. Leave it unset anywhere else. [docs/operations.md](docs/operations.md) covers HTTPS, backups and restoring.

## Tests

```powershell
python manage.py test
```

One command runs all 156 tests against a temporary PostgreSQL database in about a minute. Add `--parallel 4` to split them over four processes. GitHub Actions runs it on every pull request with PostgreSQL 17. The tests cause errors on purpose, so warnings and tracebacks scroll past. The last lines say how many ran and whether they passed.

- [docs/traceability.md](docs/traceability.md) maps all 30 requirements to the code and the tests.
- [docs/acceptance.md](docs/acceptance.md) has the load test, the browser and phone width checks, the backup drill and what hasn't been checked.

`shipments/test_concurrency.py` starts real simultaneous saves against PostgreSQL row locks, and `shipments/test_reliability.py` makes 100 changes and breaks half of them partway through.

## Project layout

```
config/         Settings, addresses, and tests for running with debug off
accounts/       Users, roles, permission checks, driver account pages
shipments/
  models.py       Shipment, Assignment, HistoryEvent, SubmissionToken
  rules.py        Status, assignment and overdue rules, no database code
  services.py     Every change to a shipment, one transaction each
  dashboard.py    Search, filters and totals
  central_time.py Reading and showing Central Time
  forms.py        What each form accepts
  views/          Pages: dispatcher.py, driver.py, and what they share
  management/     The seed_demo command
  test_*.py       Tests, next to what they cover
templates/      Server rendered pages
static/         The app's CSS and a copy of Bootstrap 5.3.9
acceptance/     The load test
docs/           Traceability, acceptance results, operations, screenshots
```

## Known limits

- It has never been hosted, and it hasn't been opened on a physical phone.
- Nothing limits repeated wrong passwords yet, and there is no page to change or reset one. `python manage.py changepassword <username>` does it from the command line.
- A dashboard left open doesn't refresh itself. It says when it was read.
- Delivered shipments stay in a driver's list, sorted with the rest by delivery time, so after 25 of them the next open one is on page 2.
- It keeps one organization's shipments. There are no customers' accounts, maps, routing or billing.
