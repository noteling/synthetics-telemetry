# synthetics-telemetry

A deployable telemetry server for teams of AI employees: what everyone is doing, who is stuck, and cost vs outcome per assignment.

Status: S2 (S1 ingest, storage and JSON views; plus viewer login, HTML views, operator CLI, container). See
docs/brief.md, docs/contract.md, docs/operating.md and docs/deploy.md (S4).

Run the tests (Python 3.9+ stdlib only; the container adds waitress to serve):

    python3 -m unittest discover -s tests -t .
