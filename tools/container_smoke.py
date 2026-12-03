"""Smoke test of a running server in its production configuration (S4; CI runs it against the built container).

Usage: python3 tools/container_smoke.py BASE_URL -- OPERATOR_CMD...
  BASE_URL      where the server answers plain HTTP, e.g. http://127.0.0.1:8080 (TLS is the proxy's job)
  OPERATOR_CMD  how to run the operator CLI against the server's data dir, e.g.
                docker exec tlm-ci python -m telemetry --data /data

The server must run WITHOUT --insecure-dev (public URL https://), so the checks cover waitress (the only server
`serve` accepts then; it answers `Server: telemetry`) and the Secure cookie flag. Stdlib only. Steps: make a
tenant, an ingest token, a read token and a viewer; ingest one envelope; read it back through the JSON twin and
through a viewer login + first-login password change + GET /. Tokens and passwords live only in this process.
Exit 0 when every check passes.
"""
import json
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

FORM = {"Content-Type": "application/x-www-form-urlencoded"}
EMPLOYEE = "employee-smoke-0001"
NAME = "Smoke Test Employee"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


def http(method, url, body=None, headers=None):
    req = urllib.request.Request(url, data=body, method=method, headers=headers or {})
    try:
        with _OPENER.open(req, timeout=10) as resp:
            return resp.status, resp.headers, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers, exc.read()


def cookie(headers, name):
    for value in headers.get_all("Set-Cookie") or []:
        if value.startswith(name + "="):
            return value.split(";")[0].split("=", 1)[1], value
    return None, ""


def csrf(page):
    m = re.search(r'name="?csrf"? value="([^"]+)"', page.decode("utf-8"))
    return m.group(1) if m else ""


class Smoke:
    def __init__(self, base, operator):
        self.base, self.operator, self.failed, self.count = base.rstrip("/"), operator, [], 0

    def check(self, name, ok, detail=""):
        self.count += 1
        detail = re.sub(r"(tlm_[a-z]+=)[^;]+", r"\1<redacted>", str(detail))
        print("%s %s %s" % ("PASS" if ok else "FAIL", name, detail), flush=True)
        if not ok:
            self.failed.append(name)

    def op(self, *args):
        r = subprocess.run(self.operator + list(args), capture_output=True, text=True, timeout=60)
        if r.returncode != 0:
            raise SystemExit("operator %s failed (%d): %s" % (args[:2], r.returncode, r.stderr.strip()))
        return r.stdout.strip()

    def wait_up(self, seconds=30):
        deadline = time.time() + seconds
        while True:
            try:
                return http("GET", self.base + "/login")
            except OSError:
                if time.time() > deadline:
                    raise
                time.sleep(0.5)

    def run(self):
        st, h, _ = self.wait_up()
        self.check("server up; Server header is waitress's ident", st == 200 and h.get("Server") == "telemetry",
                   "status %s Server=%r" % (st, h.get("Server")))
        tenant = self.op("tenant", "add", "smoke")
        ingest = self.op("token", "issue", tenant, "ingest", EMPLOYEE)
        read = self.op("token", "issue", tenant, "read", "smoke-reader")
        one_time = self.op("viewer", "add", tenant, "smoke-viewer").rsplit(": ", 1)[1]

        line = json.dumps({"v": 1, "id": EMPLOYEE + ":seen:1", "type": "employee.seen", "source": EMPLOYEE,
                           "employee": EMPLOYEE, "occurred_at": "2026-12-03T00:00:00Z",
                           "data": {"name": NAME, "role": "smoke", "kind": "employee"}})
        st, h, body = http("POST", self.base + "/v1/ingest", (line + "\n").encode(),
                           {"Authorization": "Bearer " + ingest, "Content-Type": "application/x-ndjson"})
        self.check("ingest one envelope -> 200, accepted 1", st == 200 and json.loads(body).get("accepted") == 1,
                   "%s %s" % (st, body[:200]))
        st, h, body = http("POST", self.base + "/v1/ingest", (line + "\n").encode(),
                           {"Authorization": "Bearer " + ingest, "Content-Type": "application/x-ndjson"})
        self.check("same envelope again is not accepted twice", st == 200 and json.loads(body).get("accepted") == 0,
                   "%s %s" % (st, body[:200]))

        st, h, body = http("GET", self.base + "/v1/now.json", headers={"Authorization": "Bearer " + read})
        self.check("now.json (read token) shows the employee", st == 200 and NAME in body.decode("utf-8"), str(st))

        st, h, _ = http("GET", self.base + "/login")
        pre, raw = cookie(h, "tlm_login")
        self.check("login cookie is Secure (production config)", pre and "Secure" in raw, raw)
        st, h, _ = http("POST", self.base + "/login",
                        urllib.parse.urlencode({"csrf": pre, "login": "smoke-viewer", "password": one_time}).encode(),
                        dict(FORM, Cookie="tlm_login=%s" % pre))
        sess, raw = cookie(h, "tlm_session")
        self.check("viewer one-time login -> 303 /password", st == 303 and h.get("Location") == "/password",
                   "%s %s" % (st, h.get("Location")))
        self.check("session cookie Secure HttpOnly SameSite=Strict",
                   all(flag in raw for flag in ("Secure", "HttpOnly", "SameSite=Strict")), raw)
        jar = "tlm_session=%s" % sess
        st, h, page = http("GET", self.base + "/password", headers={"Cookie": jar})
        st, h, _ = http("POST", self.base + "/password",
                        urllib.parse.urlencode({"csrf": csrf(page), "current": one_time,
                                                "new": "smoke test password, long enough"}).encode(),
                        dict(FORM, Cookie=jar))
        self.check("first-login password change -> 303 /", st == 303 and h.get("Location") == "/", str(st))
        st, h, page = http("GET", self.base + "/", headers={"Cookie": jar})
        self.check("viewer GET / (Now) shows the employee", st == 200 and NAME in page.decode("utf-8"), str(st))
        print("FAILED: %d of %d" % (len(self.failed), self.count))
        return 1 if self.failed else 0


def main(argv):
    if len(argv) < 4 or argv[2] != "--":
        print(__doc__, file=sys.stderr)
        return 2
    return Smoke(argv[1], argv[3:]).run()


if __name__ == "__main__":
    sys.exit(main(sys.argv))
