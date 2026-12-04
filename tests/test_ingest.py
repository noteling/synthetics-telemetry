"""POST /v1/ingest: per-line results, limits, auth, source binding, idempotency."""
import json
import unittest


from tests.helpers import ServerCase, bearer, call
from tests.test_contract import envelope


def ev(i, source="emp-a", **data_over):
    obj = envelope(**data_over)
    obj["id"] = "%s:%d" % (source, i)
    obj["seq"] = i
    obj["source"] = source
    obj["employee"] = source
    return json.dumps(obj)


class IngestTest(ServerCase):
    def setUp(self):
        super(IngestTest, self).setUp()
        self.tokens = self.tenant("Alpha")
        self.store = self.open_store(self.tokens["tenant"])

    def count(self):
        return self.store.conn.execute("SELECT COUNT(*) FROM events").fetchone()[0]

    def test_one_bad_line_never_rejects_the_batch(self):
        lines = [ev(1), "{broken", ev(3, status="nope"), ev(4)]
        resp = self.ingest(self.tokens["emp-a"], lines)
        self.assertEqual(resp.code, 200)
        body = resp.json()
        self.assertEqual(body["accepted"], 2)
        self.assertEqual([r["line"] for r in body["rejected"]], [2, 3])
        self.assertTrue(all(r["retry"] is False for r in body["rejected"]))
        self.assertTrue(body["rejected"][1]["error"].startswith("schema:"))
        self.assertEqual(body["rejected"][1]["id"], "emp-a:3")
        self.assertEqual(self.count(), 2)

    def test_blank_lines_are_ignored(self):
        resp = call(self.app, "POST", "/v1/ingest", "\n" + ev(1) + "\n\n", bearer(self.tokens["emp-a"]))
        self.assertEqual(resp.json(), {"accepted": 1, "duplicate": 0, "rejected": []})

    def test_unsupported_version_is_permanent(self):
        obj = json.loads(ev(1))
        obj["v"] = 3  # v1 and v2 are accepted (Now v2); any other version is permanent
        body = self.ingest(self.tokens["emp-a"], [json.dumps(obj)]).json()
        self.assertEqual(body["rejected"], [{"line": 1, "id": "emp-a:1", "error": "unsupported version", "retry": False}])

    def test_source_must_equal_token_label(self):
        body = self.ingest(self.tokens["emp-a"], [ev(1, source="emp-b")]).json()
        self.assertEqual(body["accepted"], 0)
        self.assertEqual(body["rejected"][0]["error"], "source_mismatch")
        self.assertEqual(self.count(), 0)

    def test_duplicate_and_conflict(self):
        self.ingest(self.tokens["emp-a"], [ev(1)])
        body = self.ingest(self.tokens["emp-a"], [ev(1), ev(1, title="changed")]).json()
        self.assertEqual(body["duplicate"], 1)
        self.assertEqual(body["rejected"][0]["error"], "id_conflict")
        self.assertEqual(self.count(), 1)
        diag = self.get_json(self.tokens["read"], "/v1/diagnostics.json")
        self.assertEqual(diag["sources"][0]["id_conflicts"], 1)

    def test_absent_optional_fields_are_accepted_like_null(self):
        # contract: "opt" fields may be absent or null. seq is optional in the envelope (found by the S3 replay).
        types = ("employee.seen", "work.upsert", "work.evidence", "run.started", "run.ended", "question.opened",
                 "question.closed")
        lines = []
        for i, type_ in enumerate(types, 1):
            obj = envelope(type_)
            obj["id"] = "emp-a:n%d" % i
            del obj["seq"]
            lines.append(json.dumps(obj))
        resp = self.ingest(self.tokens["emp-a"], lines)
        self.assertEqual(resp.code, 200, resp.body)
        self.assertEqual(resp.json()["accepted"], len(types))
        # the same event with seq null is the same payload: a duplicate, not an id_conflict
        obj = json.loads(lines[1])
        obj["seq"] = None
        self.assertEqual(self.ingest(self.tokens["emp-a"], [json.dumps(obj)]).json()["duplicate"], 1)

    def test_too_many_lines_is_413_and_nothing_stored(self):
        resp = self.ingest(self.tokens["emp-a"], [ev(i) for i in range(1, 502)])
        self.assertEqual(resp.code, 413)
        self.assertEqual(self.count(), 0)

    def test_too_many_bytes_is_413(self):
        big = ev(1) + "\n" + (" " * (512 * 1024))
        resp = call(self.app, "POST", "/v1/ingest", big, bearer(self.tokens["emp-a"]))
        self.assertEqual(resp.code, 413)
        self.assertEqual(self.count(), 0)

    def test_negative_content_length_is_400_and_body_not_read(self):
        big = ev(1) + "\n" + (" " * (600 * 1024))
        resp = call(self.app, "POST", "/v1/ingest", big, bearer(self.tokens["emp-a"]),
                    environ_extra={"CONTENT_LENGTH": "-1"})
        self.assertEqual(resp.code, 400)
        self.assertEqual(self.count(), 0)

    def test_no_or_bad_token_is_401(self):
        self.assertEqual(call(self.app, "POST", "/v1/ingest", ev(1)).code, 401)
        self.assertEqual(call(self.app, "POST", "/v1/ingest", ev(1), bearer("tlm_ingest_nope")).code, 401)
        self.assertEqual(call(self.app, "POST", "/v1/ingest", ev(1), {"Authorization": "Basic abc"}).code, 401)
        self.assertEqual(self.count(), 0)

    def test_revoked_token_is_401(self):
        self.control.revoke_token(self.tokens["emp-a"])
        self.assertEqual(self.ingest(self.tokens["emp-a"], [ev(1)]).code, 401)
        self.assertEqual(self.count(), 0)

    def test_wrong_method_and_unknown_path(self):
        self.assertEqual(call(self.app, "GET", "/v1/ingest", headers=bearer(self.tokens["emp-a"])).code, 405)
        self.assertEqual(call(self.app, "GET", "/nope").code, 404)

    def test_tokens_stored_hashed_only(self):
        token = self.tokens["emp-a"]
        rows = self.control.conn.execute("SELECT * FROM tokens").fetchall()
        flat = json.dumps([list(r) for r in rows])
        self.assertNotIn(token, flat)
        self.assertNotIn(token.split("_")[-1], flat)


class RateLimitTest(ServerCase):
    rate = 2.0

    def test_429_with_retry_after(self):
        tokens = self.tenant("Alpha")
        codes = [self.ingest(tokens["emp-a"], [ev(i)]).code for i in range(1, 4)]
        self.assertEqual(codes[:2], [200, 200])
        self.assertEqual(codes[2], 429)
        resp = self.ingest(tokens["emp-a"], [ev(9)])
        self.assertIn("Retry-After", resp.headers)


if __name__ == "__main__":
    unittest.main()
