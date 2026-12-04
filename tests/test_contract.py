"""Strict contract validator: every rule in docs/contract.md has a test here."""
import copy
import json
import unittest

from telemetry.contract import ContractError, payload_sha256, validate_line


def envelope(type_="work.upsert", **data_over):
    data = {
        "work.upsert": {"work_id": "w1", "title": "t", "status": "ready", "kind": "assignment",
                        "updated_at": "2026-12-03T10:00:00Z"},
        "employee.seen": {"name": "Ada", "kind": "employee"},
        "work.evidence": {"work_id": "w1", "items": [{"level": "observed", "kind": "pr", "ref": "https://x/1"}]},
        "run.started": {"run_id": "r1", "started_at": "2026-12-03T10:00:00Z"},
        "run.ended": {"run_id": "r1", "started_at": "2026-12-03T10:00:00Z", "ended_at": "2026-12-03T10:05:00Z",
                      "outcome": "finished", "cost_usd": 1.25, "work_ids": ["w1"], "attribution": "recorded"},
        "question.opened": {"question_id": "q1", "to": "owner", "to_kind": "human", "asked_at": "2026-12-03T10:00:00Z"},
        "question.closed": {"question_id": "q1", "outcome": "answered", "closed_at": "2026-12-03T10:00:00Z"},
    }[type_]
    data = dict(data, **data_over)
    return {"v": 1, "id": "emp-a:1", "type": type_, "occurred_at": "2026-12-03T10:00:00Z",
            "source": "emp-a", "seq": 1, "employee": "emp-a", "data": data}


def line(obj):
    return json.dumps(obj)


class ContractTest(unittest.TestCase):
    def assertRejected(self, obj_or_text, fragment):
        text = obj_or_text if isinstance(obj_or_text, str) else line(obj_or_text)
        with self.assertRaises(ContractError) as ctx:
            validate_line(text)
        self.assertIn(fragment, str(ctx.exception))
        self.assertFalse(ctx.exception.retry)

    def test_every_type_minimal_is_valid(self):
        for t in ("employee.seen", "work.upsert", "work.evidence", "run.started", "run.ended",
                  "question.opened", "question.closed"):
            event = validate_line(line(envelope(t)))
            self.assertEqual(event["type"], t)

    def test_timestamps_are_normalised_to_fixed_width_utc(self):
        event = validate_line(line(envelope(updated_at="2026-12-03T10:00:00.5+00:00")))
        self.assertEqual(event["data"]["updated_at"], "2026-12-03T10:00:00.500000Z")
        self.assertEqual(event["occurred_at"], "2026-12-03T10:00:00.000000Z")

    def test_version_other_than_1_or_2_is_unsupported(self):
        for v in (3, 0, "1", "2", None, True):
            obj = envelope()
            obj["v"] = v
            self.assertRejected(obj, "unsupported version")
        obj = envelope()
        del obj["v"]
        self.assertRejected(obj, "unsupported version")

    def test_unknown_field_rejected_at_envelope_and_data(self):
        obj = envelope()
        obj["body"] = "secret message body"
        self.assertRejected(obj, "unknown field body")
        self.assertRejected(envelope(note="secret note"), "unknown field data.note")
        obj = envelope("work.evidence")
        obj["data"]["items"][0]["body"] = "x"
        self.assertRejected(obj, "unknown field data.items[0].body")

    def test_missing_required(self):
        obj = envelope()
        del obj["data"]["title"]
        self.assertRejected(obj, "missing data.title")
        obj = envelope()
        del obj["occurred_at"]
        self.assertRejected(obj, "missing occurred_at")

    def test_unknown_type(self):
        obj = envelope()
        obj["type"] = "work.done"
        self.assertRejected(obj, "type not in")

    def test_enums(self):
        self.assertRejected(envelope(status="blocked"), "data.status not in")
        self.assertRejected(envelope("run.ended", outcome="ok"), "data.outcome not in")
        self.assertRejected(envelope("question.closed", outcome="dropped"), "data.outcome not in")

    def test_text_caps_reject_not_truncate(self):
        validate_line(line(envelope(title="x" * 200)))
        self.assertRejected(envelope(title="x" * 201), "data.title longer than 200")
        self.assertRejected(envelope(waiting_for="x" * 301), "data.waiting_for longer than 300")
        self.assertRejected(envelope(title=""), "data.title shorter than 1")

    def test_ids_are_restricted(self):
        obj = envelope()
        obj["id"] = "has space"
        self.assertRejected(obj, "id has a bad format")
        self.assertRejected(envelope(work_id="../etc"), "data.work_id has a bad format")

    def test_types_bool_is_not_int_and_cost_rules(self):
        self.assertRejected(envelope(priority=True), "data.priority must be integer")
        self.assertRejected(envelope("run.ended", cost_usd=-1), "data.cost_usd below 0")
        self.assertRejected(envelope("run.ended", cost_usd="1.0"), "data.cost_usd must be number")
        self.assertRejected(envelope("run.ended", cost_usd=float("inf")), "data.cost_usd must be finite")
        event = validate_line(line(envelope("run.ended", cost_usd=None)))
        self.assertIsNone(event["data"]["cost_usd"])

    def test_optional_may_be_absent_or_null(self):
        obj = envelope()
        del obj["seq"]
        validate_line(line(obj))
        validate_line(line(envelope(priority=None, waiting_for=None, wake_at=None, waiting_on=None)))

    def test_bad_timestamp(self):
        self.assertRejected(envelope(updated_at="2026-12-03 10:00"), "data.updated_at is not an RFC 3339")
        self.assertRejected(envelope(updated_at="2026-12-03T10:00:00+02:00"), "data.updated_at is not an RFC 3339")

    def test_not_json_or_not_object(self):
        self.assertRejected("{not json", "json:")
        self.assertRejected("[1, 2]", "envelope must be an object")

    def test_lists_capped(self):
        self.assertRejected(envelope("run.ended", work_ids=["w%d" % i for i in range(51)]),
                            "data.work_ids has more than 50")
        self.assertRejected(envelope("work.evidence", items=[]), "data.items has fewer than 1")

    def test_payload_sha_ignores_key_order_and_whitespace(self):
        a = envelope()
        b = copy.deepcopy(a)
        text_b = json.dumps(dict(reversed(list(b.items()))), indent=2)
        self.assertEqual(payload_sha256(validate_line(line(a))), payload_sha256(validate_line(text_b)))
        c = envelope(title="other")
        self.assertNotEqual(payload_sha256(validate_line(line(a))), payload_sha256(validate_line(line(c))))


if __name__ == "__main__":
    unittest.main()
