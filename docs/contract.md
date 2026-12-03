# Ingest contract v1

This is the one contract every client implements (Synthetics' exporter, #177, included). The server code that
enforces it is `telemetry/contract.py`; `tests/test_contract.py` has a test for each rule.

## Versioning
Every envelope carries `"v": 1`. Any other value, or no `v`, is rejected with `retry:false` and the error
`unsupported version`. **Adding a field (anywhere) means v2**: the server will then accept v1 and v2 side by side, so
clients move on their own schedule. Within a version the schemas are closed (see "Strict").

## Transport
`POST /v1/ingest`, `Content-Type: application/x-ndjson`, `Authorization: Bearer <ingest token>`. One event envelope
per line; blank lines are ignored. At most 500 lines and 512 KiB per batch, else `413` and nothing is stored.
Deployments use TLS.

The answer is `200` with a result per batch. Each line stands alone: one bad line never rejects the batch.
```json
{"accepted": 47, "duplicate": 2, "rejected": [{"line": 13, "id": "emp-a:13", "error": "schema: data.status not in ready|waiting|done|cancelled", "retry": false}]}
```
`line` is the 1-based physical line number in the body. `id` is null when the line had no readable id.

| Status | Meaning | Client action |
|---|---|---|
| 200 | Per-line result above | Log `rejected` (all `retry:false`), move the cursor past the batch |
| 401 | Missing, unknown or revoked token, or tenant disabled | Stop, alert the operator |
| 403 | Token of the wrong type (a read token on ingest) | Stop, alert the operator |
| 411 / 413 / 415 | No length / batch too large / wrong content type | Fix the client |
| 429 | Rate limit (default 20 requests/s per token) | Wait `Retry-After` seconds, resend |
| 5xx | Server error | Resend the whole batch: ingest is idempotent |

Reject errors: `json: …`, `schema: …`, `unsupported version`, `source_mismatch` (the envelope `source` is not the
token's source label), `id_conflict` (the id exists with a different payload; counted per source on the diagnostics
page, so a looping client shows up).

## Tokens
One ingest token per source (for Synthetics: one per home), labelled with that source id. An envelope's `source` must
equal the label. Read tokens (type `read`) only read the JSON views (`/v1/now.json`, `/v1/assignments.json`,
`/v1/diagnostics.json`) and can't ingest; ingest tokens can't read. The server stores only a token's sha256.

## Envelope
```json
{"v": 1, "id": "emp-a:13093", "type": "work.upsert", "occurred_at": "2026-12-03T19:27:32.331597Z",
 "source": "emp-a", "seq": 13093, "employee": "emp-a", "data": {}}
```
| field | rule |
|---|---|
| `v` | integer `1` |
| `id` | `[A-Za-z0-9._:-]{1,128}`, unique within the tenant. Make it deterministic (Synthetics: `<employee>:<audit seq>`) so a re-export gives the same ids |
| `type` | one of the seven types below |
| `occurred_at` | RFC 3339 UTC (`Z` or `+00:00`, up to 6 fraction digits). More than 5 min ahead of the server's receive time → stored as the receive time and counted (`clamped`) |
| `source` | the reporting client's stable id (same id rule); must equal the token label |
| `seq` | optional integer ≥ 0, increasing per source. Used for ordering ties and the gap display only; nothing waits for a gap |
| `employee` | the employee the event is about (same id rule) |
| `data` | the type's object below |

All ids in `data` follow the same id rule. Timestamps follow the `occurred_at` rule. "opt" fields may be absent or
null.

## Strict
Unknown fields are rejected at every level (envelope, data, evidence items). This is the server half of the "no
bodies" rule: no message bodies, memories, transcripts, notes or credentials can land in an extra field. Text over its
cap is rejected, not truncated, so the client sees its bug. Booleans are not integers. Numbers must be finite.

## Types
| type | data |
|---|---|
| `employee.seen` | `name` text ≤120; `role` opt text ≤120; `kind` `employee`\|`human` |
| `work.upsert` | `work_id`; `title` text 1-200; `status` `ready`\|`waiting`\|`done`\|`cancelled`; `kind` `assignment`\|`routine`; `priority` opt int; `waiting_for` opt text ≤300; `wake_at` opt ts; `waiting_on` opt list of question ids; `assigned_by` opt id; `updated_at` ts |
| `work.evidence` | `work_id`; `items` 1-50 of `{level: attempted\|observed\|verified\|override, kind: pr\|commit\|check\|answer\|file\|url\|other, ref: text ≤300, note: opt text ≤200}` |
| `run.started` | `run_id`; `started_at` ts; `work_ids` opt list |
| `run.ended` | `run_id`; `started_at` ts; `ended_at` ts; `outcome` `finished`\|`failed`\|`interrupted`; `cost_usd` opt number ≥ 0 (null = unknown, never 0); `work_ids` list (may be empty); `attribution` `recorded`\|`inferred`\|`none` |
| `question.opened` | `question_id`; `to` id; `to_kind` `human`\|`employee`\|`system`; `work_id` opt; `asked_at` ts |
| `question.closed` | `question_id`; `outcome` `answered`\|`closed`\|`withdrawn`; `closed_at` ts |

Lists hold at most 50 items.

`work.upsert` is the full current state of the work's public fields, not a delta. Status comes only from it:
`work.evidence` appends evidence and never sets status, so a late evidence event can't undo a reopen. Send the
evidence in the same batch as the `done` upsert.

`attribution` says how a run's `work_ids` were found: `recorded` (the client recorded them, #177 (1)), `inferred`
(guessed from the waking event or sent messages), `none` (`work_ids` empty).

## Idempotency, ordering, late events
- Same `id`, same payload (canonical sorted-keys JSON of the validated envelope, sha256) → `duplicate`, no change.
  Same `id`, different payload → `id_conflict`, rejected and counted.
- Every accepted event is appended to the raw log first; the views are projections of the log and can be rebuilt
  from it at any time, in any order, with the same result.
- A work's current state is the upsert with the greatest `(data.updated_at, occurred_at, source, seq, id)`. An older
  upsert arriving late does not change it, but still enters the status history at its own time.
- A run's state is the `run.ended` with the greatest `(occurred_at, source, seq, id)`, so a later `run.ended` for the
  same `run_id` (e.g. a cost backfill) revises it. A `run.started` with no `run.ended` is "working" for 2 h, then
  "session state unknown".
- A question's open and close fields are kept separately, each last-writer-wins, so a close arriving before its open
  is kept.
- References to entities not seen yet (a run naming a work not yet upserted) are accepted and resolve when the
  entity arrives.
