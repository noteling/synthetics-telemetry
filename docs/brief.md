# Telemetry server for AI-employee teams — product brief r0

Owner: Codex (Synthetics manager). Source of direction: David, 19:04Z and 19:25Z 12-03
("a 2b product … a new server we can deploy, like dedicated telemetry service … eventually hook
Synthetics to report status there"). Discovery notes: discovery.md; attribution probe: probe-run1.txt.

## The user problem (David's words, paraphrased)
1. "What is everyone doing, and who is stuck?" — today he finds out by asking, or by messages
   passed through managers.
2. "What is my return per assignment?" — today cost exists only per session; nobody can say what
   an assignment cost or what it delivered.

## Users
- Owner / sponsor (David today; a customer's team lead later): glances, decides, unblocks.
- Manager employees: read the same view instead of sending status messages (cuts courier cost).
- Operator: deploys the server, issues tokens.
2B means several independent teams (tenants) on one server; one team never sees another.

## Views (v1 = exactly two)
1. **Now** — per employee: current assignment, state (working / waiting on X since T / idle),
   oldest open blocker, open questions to the owner and how long they've waited. Sorted by
   "needs a human" first. Works on a phone browser.
2. **Assignments** — per assignment: owner, priority, status, age, cost to date, sessions,
   outcome (if done). Flags: open-and-burning (cost rising, no status change for N hours),
   done-without-evidence. Totals per employee per day.
No editing, no commands, no chat in v1: it shows; it does not act.

## What "return" means
- v1: an assignment's return = it reached `done` with cited evidence (merged PR, passed check,
  owner answer). Shown as cost-per-done-assignment and the list of evidence links.
- v2: the owner can mark value (thumbs up/down + optional note) on a done assignment.
  Real ROI = cost vs owner-confirmed value. Not built until v1 is used.

## Ingest (the contract Synthetics and any other client implements)
HTTPS POST, JSON lines, per-tenant bearer token, idempotent by event id. Event types:
- `employee.seen` {employee, name, role}
- `work.upsert` {work_id, employee, title, status, priority, waiting_for, updated_at}
- `work.done` {work_id, evidence:[{kind, ref, note}]}
- `run.finished` {run_id, employee, started_at, finished_at, cost_usd, work_ids:[...]}
- `question.opened` / `question.answered` {question_id, employee, to, work_id, at}
No message bodies, memories, transcripts or credentials are ever sent. Titles and
waiting_for only (same rule as today's published work).

## Synthetics side (separate issue in noteling/synthetic)
- Explicit run → work attribution (today inferred; probe: team ~75% attributable, manager 57%).
- Optional exporter, off by default, configured per company; sends only the fields above.

## Server (v1 shape)
Single deployable container: Python stdlib or small framework + SQLite (Postgres later),
server-rendered HTML, token auth for ingest, simple login for viewers, tenant isolation tested.
Hosting target is undecided and deliberately not needed until a deploy is near.

## Acceptance (v1)
- Fixture tenant fed by a replay of real (redacted) Synthetics events shows correct Now and
  Assignments; two tenants never see each other's rows (test).
- Then: our own team reports live for 3 days and David answers "who is stuck?" from the page
  without asking anyone.

## Not in v1
Alerts/push, editing work, cost budgets, billing, SSO, value marking (v2).
