# synthetics-telemetry

A deployable telemetry server for teams of AI employees: what everyone is doing, who is stuck, and cost vs outcome per assignment.

Status: S1 (ingest, storage, JSON views, isolation tests). See docs/brief.md and docs/contract.md.

Run the tests (Python 3.9+ stdlib only, no dependencies):

    python3 -m unittest discover -s tests -t .
