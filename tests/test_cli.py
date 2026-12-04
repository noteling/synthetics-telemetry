"""S2 operator CLI and container files."""
import io
import json
import os
import re
import stat
import unittest

from telemetry import cli
from telemetry.store import Control

from tests.helpers import HERE, ServerCase, bearer, call
from tests.test_ingest import ev

ROOT = os.path.dirname(HERE)


class CliTest(ServerCase):
    def run_cli(self, *argv, stdin=""):
        out = io.StringIO()
        cli.main(["--data", self.data_dir] + list(argv), out=out, stdin=io.StringIO(stdin))
        return out.getvalue()

    def test_tenant_token_viewer_lifecycle(self):
        tenant = self.run_cli("tenant", "add", "Alpha").strip()
        self.assertRegex(tenant, r"^t_[0-9a-f]{16}$")
        self.assertIn(tenant, self.run_cli("tenant", "list"))
        ingest = self.run_cli("token", "issue", tenant, "ingest", "emp-a").strip()
        read = self.run_cli("token", "issue", tenant, "read", "reader").strip()
        self.assertEqual(self.ingest(ingest, [ev(1)]).code, 200)
        self.run_cli("token", "revoke", stdin=ingest + "\n")
        self.assertEqual(self.ingest(ingest, [ev(2)]).code, 401)
        self.assertEqual(call(self.app, "GET", "/v1/now.json", headers=bearer(read)).code, 200)
        said = self.run_cli("viewer", "add", tenant, "ann")
        password = said.strip().rsplit(" ", 1)[1]
        self.assertEqual(self.login("ann", password).code, 303)
        self.run_cli("viewer", "disable", "ann")
        self.assertEqual(self.login("ann", password).code, 401)
        with self.assertRaises(SystemExit):
            self.run_cli("viewer", "disable", "ann")
        self.run_cli("tenant", "disable", tenant)
        self.assertEqual(call(self.app, "GET", "/v1/now.json", headers=bearer(read)).code, 401)

    def test_setting_shows_and_sets_only_health_thresholds(self):
        t = self.tenant("Alpha")
        shown = self.run_cli("setting", t["tenant"])
        self.assertEqual(shown, "a2a_after_min 120\nai_fail_runs 3\nhealth_stale_min 10\nstuck_inbox_min 15\n"
                                "stuck_run_min 45\n")
        self.assertIn("ai_fail_runs 5\n", self.run_cli("setting", t["tenant"], "ai_fail_runs", "5"))
        self.assertEqual(self.open_store(t["tenant"]).health_settings()["ai_fail_runs"], 5)
        for bad in (("burn_usd", "3"), ("ai_fail_runs", "0"), ("ai_fail_runs", "-2"), ("ai_fail_runs", "x"),
                    ("ai_fail_runs",)):
            with self.assertRaises(SystemExit):
                self.run_cli("setting", t["tenant"], *bad)
        self.assertIn("ai_fail_runs 5\n", self.run_cli("setting", t["tenant"]))

    def test_revoke_needs_stdin(self):
        with self.assertRaises(SystemExit):
            self.run_cli("token", "revoke", stdin="")

    def test_rebuild_and_export(self):
        t = self.tenant("Alpha")
        self.ingest(t["emp-a"], [ev(1), ev(2)])
        self.assertIn("replayed 2 events", self.run_cli("rebuild", t["tenant"]))
        path = os.path.join(self.data_dir, "export.ndjson")
        self.assertIn("exported 2 events", self.run_cli("export-tenant", t["tenant"], path))
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        with open(path, encoding="utf-8") as fh:
            lines = [json.loads(line) for line in fh]
        self.assertEqual([line["seq"] for line in lines], [1, 2])
        with self.assertRaises(FileExistsError):
            self.run_cli("export-tenant", t["tenant"], path)

    def test_delete_tenant_needs_confirm_and_removes_everything(self):
        a = self.tenant("Alpha")
        b = self.tenant("Beta")
        self.control.add_viewer(a["tenant"], "ann")
        with self.assertRaises(SystemExit):
            self.run_cli("delete-tenant", a["tenant"], "--confirm", b["tenant"])
        self.assertTrue(os.path.exists(os.path.join(self.data_dir, "tenants", a["tenant"] + ".sqlite3")))
        self.run_cli("delete-tenant", a["tenant"], "--confirm", a["tenant"])
        self.assertFalse(any(name.startswith(a["tenant"]) for name in os.listdir(os.path.join(self.data_dir, "tenants"))))
        conn = Control(self.data_dir)
        self.addCleanup(conn.close)
        for table in ("tenants", "tokens", "viewers"):
            self.assertEqual(conn.conn.execute("SELECT COUNT(*) FROM %s WHERE %s = ?" % (
                table, "id" if table == "tenants" else "tenant_id"), (a["tenant"],)).fetchone()[0], 0, table)
        self.assertEqual(self.ingest(b["emp-a"], [ev(1)]).code, 200)  # the other tenant is untouched
        self.assertEqual(self.ingest(a["emp-a"], [ev(1)]).code, 401)

    def test_serve_refuses_without_https_unless_insecure_dev(self):
        ran = []
        runner = lambda app, host, port: ran.append((app.secure_cookies, host, port))  # noqa: E731
        old = os.environ.pop("TELEMETRY_PUBLIC_URL", None)
        self.addCleanup(lambda: old is not None and os.environ.__setitem__("TELEMETRY_PUBLIC_URL", old))
        for argv in ([], ["--public-url", "http://example.test"]):
            args = cli.parser().parse_args(["--data", self.data_dir, "serve"] + argv)
            with self.assertRaises(SystemExit):
                cli.cmd_serve(args, io.StringIO(), runner=runner)
        self.assertEqual(ran, [])
        args = cli.parser().parse_args(["--data", self.data_dir, "serve", "--public-url", "https://t.example"])
        cli.cmd_serve(args, io.StringIO(), runner=runner)
        os.environ["TELEMETRY_PUBLIC_URL"] = "https://t.example"
        cli.cmd_serve(cli.parser().parse_args(["--data", self.data_dir, "serve", "--port", "9000"]), io.StringIO(),
                      runner=runner)
        del os.environ["TELEMETRY_PUBLIC_URL"]
        cli.cmd_serve(cli.parser().parse_args(["--data", self.data_dir, "serve", "--insecure-dev"]), io.StringIO(),
                      runner=runner)
        self.assertEqual(ran, [(True, "0.0.0.0", 8080), (True, "0.0.0.0", 9000), (False, "0.0.0.0", 8080)])


class ContainerFilesTest(unittest.TestCase):
    def read(self, name):
        with open(os.path.join(ROOT, name), encoding="utf-8") as fh:
            return fh.read()

    def test_requirements_pin_every_package_by_hash(self):
        text = self.read("requirements.txt")
        reqs = [line for line in text.splitlines() if line and not line.startswith(("#", " "))]
        self.assertEqual(reqs, ["waitress==3.0.2 \\"])
        self.assertRegex(text, r"--hash=sha256:[0-9a-f]{64}")

    def test_dockerfile_installs_with_hashes_and_runs_unprivileged(self):
        text = self.read("Dockerfile")
        self.assertIn("--require-hashes", text)
        self.assertRegex(text, r"(?m)^USER 10001$")
        self.assertIn('ENTRYPOINT ["python", "-m", "telemetry", "--data", "/data"]', text)
        self.assertNotIn("--insecure-dev", re.sub(r"(?m)^#.*$", "", text))

    def test_dockerfile_pins_every_base_image_by_digest(self):
        """S4: a tag can move under us; every FROM names an image by its sha256 digest."""
        froms = re.findall(r"(?mi)^FROM\s+(\S+)", self.read("Dockerfile"))
        self.assertTrue(froms)
        for image in froms:
            self.assertRegex(image, r"@sha256:[0-9a-f]{64}$", image)


if __name__ == "__main__":
    unittest.main()
