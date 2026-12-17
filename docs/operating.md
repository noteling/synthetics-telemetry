# Operating synthetics-telemetry (S2)

## Deploy
One container, one volume. HTTP on port 8080 behind a proxy or platform that terminates TLS.
Hosting options, TLS, backups and the base-image digest refresh: `docs/deploy.md`.

    docker build -t synthetics-telemetry .
    docker run -d -p 8080:8080 -v telemetry-data:/data \
        -e TELEMETRY_PUBLIC_URL=https://telemetry.example.com synthetics-telemetry

`serve` refuses to start unless the public URL is `https://`: the session cookie is `Secure`. `--insecure-dev`
(local development only) serves plain HTTP and drops `Secure`; without waitress it falls back to `wsgiref`.
The only dependency, waitress, is installed with `pip --require-hashes` from `requirements.txt`. The container
runs as uid 10001 and writes only `/data` (`control.sqlite3`, `tenants/<id>.sqlite3`).

## Operator commands
All take `--data DIR` first (in the container: `docker exec <c> python -m telemetry --data /data ...`).

| Command | What it does |
|---|---|
| `tenant add NAME` | new tenant; prints its id |
| `tenant list` / `tenant disable ID` | disable = every token, viewer and session of it stops at once |
| `token issue ID ingest LABEL` | ingest token that may send only as source LABEL; printed once |
| `token issue ID read LABEL` | read token for the JSON twin (`/v1/now.json`, `/v1/assignments.json`, `/v1/diagnostics.json`) |
| `token revoke` | reads the token from stdin (never on the command line) |
| `viewer add ID LOGIN` | viewer of one tenant; prints a one-time password, changed at first login |
| `viewer disable LOGIN` | ends every session of it at once |
| `rebuild ID` | replay the raw log into the views |
| `setting ID [KEY VALUE]` | show the Now v2 health thresholds, or set one (minutes; `ai_fail_runs` a count): `health_stale_min`, `ai_fail_runs`, `stuck_inbox_min`, `stuck_run_min`, `a2a_after_min` |
| `export-tenant ID FILE` | the raw log as NDJSON, mode 0600; refuses an existing FILE |
| `delete-tenant ID --confirm ID` | removes the tenant's file and its control rows; irreversible |

## Viewers
- `/login` → `/` (Now), `/assignments`, `/diagnostics`. No JavaScript; Now refreshes every 60 s. Every page uses one
  stylesheet served by the app at `/static/app.css` (system fonts, light and dark following the browser); the CSP
  allows styles only from it (`style-src 'self'`) and nothing else from anywhere, so the pages work offline.
- `/assignments` is the **Results** page (ROI S1, 12-05): per employee over the last 7 days, what was finished and
  what it used ("about $X of plan usage (not billed)", whole dollars; exact values stay in `/v1/assignments.json`),
  then "Spent without a result yet" (open assignments by cost), then "Finished" (newest first, with what each
  delivered: links first, then the kind of proof in words, never the raw evidence note). A run's cost is split
  equally over the works it touched, so a single item is "about". JSON adds `summary` per employee,
  `delivered` and `recent_usd` per assignment, `window_cost_usd` per upkeep row; every earlier key stays.
- Diagnostics "Gaps" lists seq ranges a source never sent. From Lantern they are normal and grow with every pass:
  `seq` is the home's audit seq and Lantern sends only work, run and question rows, so memory, outbox, event,
  job and runtime rows leave gaps. A gap is a loss only if the home has a work/run/question row inside it.
- Now shows a health pill per employee (see "v2 (Now v2)" in contract.md). A client still on v1 shows ⚪ "health
  unknown", never red.
- The tenant comes only from the session cookie. Tokens never open these pages and the cookie never opens the
  JSON twin or ingest.
- Session cookie: 32 random bytes, only its SHA-256 stored; `HttpOnly; Secure; SameSite=Strict`; 14 days, sliding.
  Logout, password change (other sessions), viewer disable and tenant disable end sessions at once.
- Every POST carries a CSRF token: the login form a double-submit cookie, logout and password change the session's.
- Login and password attempts: 5 per minute per login and per client address (behind a proxy the address is the
  proxy's, so the per-login limit is the one that holds). Only a well-formed login gets a bucket, and the limiter
  keeps at most 10,000 buckets: refilled ones are dropped, and while all are draining a new address waits.
- Password hashes: scrypt (n=2^14, r=8, p=1); on a Python without `hashlib.scrypt` (macOS system 3.9)
  PBKDF2-HMAC-SHA256 with 600,000 iterations. The hash names its scheme.
  A data dir made in the container holds scrypt hashes, so its viewers can't log in on a host whose Python
  lacks `hashlib.scrypt`: serve it from the container (or a Python with scrypt), or re-add the viewers there.

## Replay check of a Synthetics home (S3)
`tools/extract.py` turns one Synthetics state file into contract NDJSON, and `tools/check_replay.py` checks it.
Both open the file read-only in place (`file:...?mode=ro` plus `PRAGMA query_only=1`) and never copy it. They select
only named columns and JSON paths, so bodies, notes, descriptions, memories and evidence never leave SQLite. The output
keys must equal the allowlist, or the extract stops.
```
python3 -m tools.extract HOME/state.sqlite3 --from 2026-11-30T19:00:00Z --to 2026-12-03T19:00:00Z --human david
python3 -m tools.check_replay HOME/state.sqlite3 /tmp/tlm-extract-XXXX/events.ndjson --from ... --to ...
```
The checker replays the NDJSON into a temporary server at clock TO. It compares cost, attributed cost, run count,
the waiting set and the oldest blocker with its own SQL over the source, and exits 1 on any difference. The extract
may name people or customers in titles: keep it out of the repo and delete it after the check.

## Optional employee access report (direct local installation only)

Read-only, off by default. Not part of hosted telemetry, its ingest, API or tenant export.
Use a private data directory (0700) on a trusted single-user host. Do **not** share it with
a public instance. No proxy or tunnel: HTTP loopback cookies are not Secure and are shared
across ports on the same host. Local processes and the OS account must be trusted.

One-time owner deployment step, from this repo with the portal stopped. Run in the owner
environment with Synthetics importable. Check the tenant and immutable viewer ID against
the intended login; do not select by name, token or creation order. Verify every supplied
home belongs to this tenant: the export uses your explicit mapping, not ingest data.

    python3 -m telemetry --data "$DATA" viewer list "$TENANT"
    sh tools/bind-access.sh "$DATA" "$TENANT" "$VIEWER_ID" "$HOME_ONE" "$HOME_TWO"

Check the printed viewer ID **and login** before restarting. The sole binding replaces any
previous one and signs out affected tenants. To revoke, run
`python3 -m telemetry --data "$DATA" access-unbind`. On error or mismatch leave stopped
and verify revocation. The portal itself needs only telemetry and its private data, **not**
access to homes. Restart it without the owner's environment:

    python3 -m telemetry --data "$DATA" serve --host 127.0.0.1 --port 8741 --insecure-dev --local-access

Sign back in at http://127.0.0.1:8741/ and follow Employee access. Saved executor settings
can differ from a running worker. “Assume on” means there is no proven denial; it is not
a probe of Keychain, mail or browser access. No settings can be changed here.

Refresh owner-side after changes, always with the complete home list:

    python3 -m tools.access_export --data "$DATA" "$TENANT" "$HOME_ONE" "$HOME_TWO"

Do not overlap with deletion or rebinding. The exporter opens databases read-only and
atomically replaces `tenants/<tenant>.access.json` (0600); failure can leave an older report.
It contains employee IDs, names, mode and active grant paths. Treat these labels and paths
as private; never put credentials in them. No purpose text or credential references are
exported. Unbinding prevents viewing but retains the file; remove it when retiring access.
Tenant deletion also removes it. Exclude reports from portable backups; after restoring a
control database check bindings and invalidate restored sessions before serving.

To verify the owner workflow against a matching Synthetics installation without changing
any real accounts, run `python3 -m tools.check_access` from this checkout. It uses temporary
employees and a disposable portal, and never starts a listener.
