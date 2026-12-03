# Deploying synthetics-telemetry (S4)

One page for whoever runs the server. Commands and server rules are in `docs/operating.md`.

## What an operator needs

1. **One host that runs one container.** Exactly one instance: each tenant is a SQLite file, so there is no
   horizontal scaling and no second replica on the same volume. Load is small (one Synthetics home sends about 250
   events a day).
2. **TLS in front.** The server speaks plain HTTP on 8080. The platform or a proxy (for example Caddy with automatic
   Let's Encrypt) terminates HTTPS. Set `TELEMETRY_PUBLIC_URL=https://…`. `serve` refuses to start without it,
   because the viewer cookie is `Secure`.
3. **A persistent volume at `/data`.** It holds `control.sqlite3` and `tenants/*.sqlite3`. Back it up: a daily copy
   of the volume, or `export-tenant` per tenant. Losing it loses the history. Lantern can refill from the homes'
   audit logs only with `start: all`.
4. **Tokens and viewers, issued with `docker exec`:**
   - `tenant add NAME`
   - one `token issue TENANT ingest <employee id>` per Synthetics home. The label must be the employee id.
   - `viewer add TENANT LOGIN` for each person who looks.

   Each ingest token goes into that home's `token_file` (mode 0600) in the owner's `lantern/config.json`, with
   `"url": "https://<host>/v1/ingest"`. Tokens are printed once and never logged.
5. **Updates:** rebuild the image from a new commit and restart it on the same volume. Schema changes apply on open.

## The base image is pinned by digest

`FROM python:3.12-slim@sha256:5b5fe805…` is the multi-arch OCI index Docker Hub served for the tag on 2026-12-03. A
tag can move; a digest can't, so security updates to the base are a deliberate refresh:

    T=$(curl -s "https://auth.docker.io/token?service=registry.docker.io&scope=repository:library/python:pull" \
        | python3 -c "import sys,json;print(json.load(sys.stdin)['token'])")
    curl -sI -H "Authorization: Bearer $T" -H "Accept: application/vnd.oci.image.index.v1+json" \
        https://registry-1.docker.io/v2/library/python/manifests/3.12-slim | grep -i docker-content-digest

Put the new digest in the Dockerfile, rebuild, and run the tests and the smoke test.

## Hosting options

Prices are list prices as I knew them in mid-2026, **not checked today**: confirm them at sign-up.

| option | about per month | setup effort | notes |
|---|---|---|---|
| **Fly.io** (1 shared-cpu machine 256 MB + 1 GB volume) | US$2-5 | low: `fly launch` from the Dockerfile, `fly volumes create`, automatic certificates | the volume is tied to one machine, which fits the one-instance rule; volume snapshots are daily; needs a card |
| **Small VPS** (e.g. Hetzner CX22) + Docker + Caddy | €4-6 | medium: OS updates, firewall, Caddy config, our own backups | full control and cheapest per resource; someone owns patching |
| **Render** web service (Starter) + 1 GB persistent disk | US$7-8 | low: connect the repo, add a disk at `/data`, automatic TLS | a disk turns off zero-downtime deploys (restarts briefly); needs a paid plan |

None of the three needs a container runtime on the operator's Mac: Fly.io builds on its remote builder
(`fly deploy`), Render builds from the repo, and the VPS builds on itself (`git clone` + `docker build`).

Not suitable as it stands: serverless platforms without a block volume (e.g. Cloud Run, Lambda). SQLite needs a
real disk with one writer.

## What S4 verified, and what it didn't

- Verified locally (2026-12-03): waitress on 127.0.0.1 with `--insecure-dev`, and Synthetics' Lantern `once` from
  two temporary homes. Ingest returned 200 with 0 rejects; a second pass was idempotent; Now and Assignments (JSON
  and HTML) showed the expected rows. Viewer login, first-login password change and cookie flags passed. Two tenants
  never saw each other's rows, and an ingest token can't send as another source.
- The container itself: **image unbuilt locally; CI unavailable.** This Mac has no container runtime, and the CI
  workflow can't be pushed: GitHub requires the `workflow` scope to add `.github/workflows/*`, and the team's token
  lacks it. The workflow is ready at `ci/container.yml`; moved to `.github/workflows/`, it builds the image on every PR
  and push to main, runs it with an `https://` public URL (waitress, `Secure` cookies) and runs
  `tools/container_smoke.py`: one envelope ingested, read back through the JSON twin and through a viewer login and `GET /`. It pushes nothing
  and uses no secrets. Until it runs, the base digest and the Dockerfile are checked only by
  `tests/test_cli.py`, and the smoke has run only against waitress on the host in production mode (9/9).
- Run the same smoke against any deployment's operator CLI:
  `python3 tools/container_smoke.py http://127.0.0.1:8080 -- docker exec <c> python -m telemetry --data /data`.
  It makes a tenant named `smoke`: run it on a fresh volume, or `delete-tenant` it afterwards.

## First live Lantern install (owner runbook)

Lantern is installed by the owner only (`docs/lantern.md` in noteling/synthetic, "Install"). Every step before
the last two is a check that changes nothing on the Mac; stop at the first one that fails.

1. **Server ready.** `https://<host>/login` answers 200 with a valid certificate. On the server:
   `tenant add <company>`, then one `token issue <tenant> ingest <employee id>` per home that will export, and
   `viewer add <tenant> <login>` for each person who looks.
2. **Token files.** One file per home outside every home and outside the repo, e.g.
   `~/.synthetics-secrets/<employee id>.ingest-token`, `chmod 600`, owned by the user who runs Lantern.
3. **Config.** `<company root>/lantern/config.json` with `"url": "https://<host>/v1/ingest"` and, per home,
   `home`, `token_file` and `"start": "now"` (`all` is a deliberate backfill of the whole history).
4. **Check (sends nothing, opens no home):** `python3 -m synthetics lantern check --root <company root>`.
5. **One pass from the owner's shell, not from an employee session:**
   `python3 -m synthetics lantern once --root <company root>`, then `lantern status --root <company root>`:
   every home `last_ok_at` set, no `last_error_code`, `rejected_total` 0.
6. **Look.** Log in as the viewer: Now lists each exporting employee, Assignments their open works.
7. **Install** the LaunchAgent (`lantern plist ... > ~/Library/LaunchAgents/<label>.plist`, then
   `launchctl bootstrap gui/$(id -u) <plist>`), and after one `interval_s` check `lantern status` again.
8. **Roll back:** `launchctl bootout gui/$(id -u)/<label>` or remove the config. The homes are untouched:
   Lantern only reads them, and the server keeps what it received (`delete-tenant` to remove it).
