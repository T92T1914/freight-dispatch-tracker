# Acceptance results

These are the checks behind the nonfunctional requirements, run on December 27, 2026 against revision `12c683b`. Later commits only change documentation and docstrings. [traceability.md](traceability.md) covers the functional requirements.

**The computer:** Windows 11 Pro 10.0.26300, AMD Ryzen 7 7800X3D, 64 GB of memory, Python 3.13.3, PostgreSQL 18.1, Django 5.2.20, Waitress 3.0.2. The app, the database and the browsers all ran on it. Every person and shipment is made up.

## NFR1 Performance: met

`acceptance/load_test.py` signs in 10 simulated users, 3 dispatchers and 7 drivers, who each wait 1 second after a page before asking for the next. It ran for 5 minutes against 500 shipments and 25 drivers, with debug off.

| Measured | Result | Target |
| --- | --- | --- |
| Requests | 3,000 | 200 or more |
| Mix | 70% reads, 30% updates | 70% reads, 30% updates |
| 95% answered within | 25.1 ms | 2,000 ms |
| Slowest | 153.7 ms | none set |
| Server errors | 0 | 0 |
| History events added | 900, one for each update | one for each update |

The app and PostgreSQL were held to 4 logical processors, as the specification asks. The 8 GB memory limit wasn't enforced. At the end the app's peak was 65 MB and PostgreSQL's 13 processes added up to 253 MB, which counts their shared memory more than once. This was one computer talking to itself, so it says nothing about a slow network.

To run it yourself, load the bigger data set into an empty database, start the app with debug off, and point the script at it:

```powershell
python manage.py seed_demo --load-test --password "pick a demo password"
python acceptance/load_test.py http://127.0.0.1:8000 --password "pick a demo password"
```

## NFR2 Reliability: met

- `shipments/test_reliability.py` makes 100 changes. 50 are allowed to finish and 50 are broken at one of four points between the first write and the last. All 50 finished changes had their history event, and none of the broken ones left anything behind.
- A driver saved a pickup, then the app was restarted, then PostgreSQL. All 12 tables were identical each time (sessions are left out because every page view renews one), the driver was still signed in, and the app reconnected without help.

## NFR3 Passwords: met

- An 11 character password and a common one are refused, for new drivers and for the first dispatcher.
- Stored passwords are PBKDF2 with SHA-256, 1,000,000 rounds and a different salt for every account.
- The server log from the browser runs below was searched for the password that worked and the one that didn't. Neither appears.

## NFR4 Sessions and requests: met on one computer

- Tests cover the 30 minute expiry, sign out ending the old session, and a save without a CSRF token.
- The browser runs went through a local HTTPS proxy with debug off. The session cookie came back `Secure`, `HttpOnly`, `SameSite=Lax` with a 30 minute age, and a sign in without the CSRF cookie got a 403.
- The app hasn't been hosted, so there is no public address or real certificate to inspect.

## NFR5 Backup and recovery: met

The steps in [operations.md](operations.md), on 500 shipments and 1,583 history events:

| Step | Result |
| --- | --- |
| `pg_dump` | 0.1 s, 191 KB |
| Restore into a new empty database | 0.5 s (limit 10 minutes) |
| Tables with identical rows | 13 of 13 |
| Constraints and foreign keys | 105 of 105 the same |
| Editing history in the restored copy | Still refused by the trigger |
| Signing in to the restored copy | Dispatcher and driver both work, and the driver still can't open someone else's shipment |

With the database stopped, a page gave up after 3.0 seconds and `/healthz` answered 503. Both recovered when it came back.

## NFR6 Phone widths: met in an emulated viewport

17 pages, error states included, were measured in headless Chrome at 360, 390 and 1280 pixels wide. None scrolled sideways, no text was smaller than 16 pixels, and every button, field and stand-alone link was at least 44 pixels in both directions. One link inside a sentence is shorter than that. **No physical phone was used.**

## NFR7 Accessibility: met for the checks listed

- Signing in, creating, assigning, correcting, searching, recording a pickup, reporting a delay and signing out all worked with the keyboard alone. Focus was visible at every stop, and every field had a label.
- Errors are written next to the field and tied to it for screen readers.
- The lowest text contrast on any page was 4.5 to 1.
- No screen reader was used.

## NFR8 Browsers: partly met

The same workflow ran in each one: a failed sign in, creating, assigning, correcting and delivering a shipment, a conflict, a refused page and signing out.

| Browser | Width | Result |
| --- | --- | --- |
| Chrome 159.0.8154.113 | 1280, 360 and 390 | 26 of 26 checks each |
| Edge 159.0.4402.78 | 1280 | 26 of 26 |
| Firefox 156.0 (Playwright's build) | 1280 | 26 of 26 |
| WebKit 26.6 (Playwright's Windows build) | 1280 and 390 | 26 of 26 each |
| Chrome on Android | | **Not tested** |
| Safari on an iPhone | | **Not tested** |

WebKit is the engine inside Safari, so that run is a good sign and not a substitute. The two phone browsers need real phones, and until then this requirement isn't met.

## NFR9 Installation: met

The README's own PowerShell commands were read out of the file and run in a new folder, with a new virtual environment, a new database and no package cache. Only the address to clone, the database account and the demo password were changed.

| Step | Time |
| --- | --- |
| Clone, virtual environment, packages | 26.7 s |
| Create the database and its tables | 2.2 s |
| Load the demo | 2.6 s |
| Start it, sign in and see all six shipments with their styles | 2.4 s |
| **Total** | **33.9 s** (limit 30 minutes) |

Reading and typing them takes a person longer. This was the same computer, so Python, PostgreSQL and Git were already there. All 156 tests passed in the new copy.

## NFR10 Regression checks: met

- `python manage.py test` runs all 156 tests in about a minute. They pass with debug on and off.
- Together they run 99% of the app's lines and branches, measured with coverage.py 7.18.1. `services.py` and `rules.py`, which decide every change to a shipment, are at 100%. The 11 lines that never run are mostly server start-up and rare error messages.
- To see whether the tests notice a mistake, 32 rules were broken one at a time, at least one for each functional requirement. Examples are removing the row lock, letting a driver open any shipment, and counting delivered shipments as overdue. At least one test failed for each of the 32, and an untouched copy passed.
