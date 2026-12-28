# Running and looking after the app

The commands are for PowerShell on Windows and assume the folder, virtual environment and variables from the README's setup steps. `$pg` is PostgreSQL's `bin` folder.

## Putting it on a server

The app has run this way on one computer, behind a local HTTPS proxy. It hasn't been hosted yet.

1. Set `DJANGO_SECRET_KEY`, `DJANGO_ALLOWED_HOSTS` and the `DB_` variables. Leave `DJANGO_DEBUG` and `DJANGO_SECURE_COOKIES` unset, so debug is off and cookies are only sent over HTTPS.
2. Run `python manage.py migrate`, then `python manage.py collectstatic --noinput`.
3. Put the app behind something that handles HTTPS, and set `DJANGO_BEHIND_HTTPS_PROXY` to `1`. The proxy has to set `X-Forwarded-Proto` itself and drop any copy a browser sends.
4. Start Waitress and tell it which address the proxy connects from. Without these two options Waitress removes the header, Django thinks the page came over plain HTTP, and every sign in is refused with a 403.

   ```powershell
   waitress-serve --listen=127.0.0.1:8000 --trusted-proxy=127.0.0.1 --trusted-proxy-headers=x-forwarded-proto config.wsgi:application
   ```

5. Create the first dispatcher with the command in the README.
6. Point an uptime check at `/healthz`. It answers 200 while the app can reach its database and 503 when it can't.

Errors and refused requests go to the server window, so keep that output somewhere.

## Every day

```powershell
& "$pg\pg_dump.exe" -U postgres -Fc -f freight_dispatch.dump freight_dispatch
python manage.py clearsessions
```

The first command writes one compressed file with every table, the history and the triggers that protect it. The file holds customer names and password hashes, so keep it as private as the database, and keep a copy on another machine.

The second removes expired sessions. They can't be used after 30 minutes either way, but the rows stay in the table until something deletes them.

## Restoring a backup

Restore into a new, empty database. The old one stays as it was until you're sure.

```powershell
& "$pg\createdb.exe" -U postgres freight_dispatch_restored
& "$pg\pg_restore.exe" -U postgres --exit-on-error -d freight_dispatch_restored freight_dispatch.dump
$env:DB_NAME = "freight_dispatch_restored"
python manage.py migrate --check
```

`migrate --check` prints nothing when the backup matches this version of the code. If the backup is older, run `python manage.py migrate`. Then restart the app, sign in, and open a shipment you know.

[acceptance.md](acceptance.md) has the last timed drill.

## Restarting

The app and the database can each be restarted on their own. Saved changes and signed in sessions are both in PostgreSQL, so neither is lost. While the database is down, pages give up after about 3 seconds (6 if `DB_HOST` is `localhost` on Windows, which tries two addresses) and tell the person to check a shipment before resending anything. The app reconnects by itself.

## What isn't handled yet

- Nothing limits repeated wrong passwords. Put a limit on `/accounts/login/` at the proxy before this faces the internet.
- There is no page to change a password or to reset a forgotten one. `python manage.py changepassword <username>` sets a new one.
- A deactivated driver can't be reactivated from the pages, and a dispatcher account can only be made with the README's command.
