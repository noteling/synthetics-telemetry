import io

from telemetry import cli
from .helpers import ServerCase, call, form_cookie


class Access(ServerCase):
    def setUp(self):
        super().setUp()
        self.a = self.tenant('one')['tenant']
        self.cookie = self.viewer(self.a, 'owner')
        self.owner = self.viewer_id('owner')

    def viewer_id(self, login):
        return self.control.conn.execute("SELECT id FROM viewers WHERE login=?", (login,)).fetchone()[0]

    def command(self, *args):
        out = io.StringIO()
        cli.main(['--data', self.data_dir, *args], out=out)
        return out.getvalue()

    def get(self, cookie, **extra):
        return call(self.app, 'GET', '/access', headers={'Cookie': cookie, 'Host': '127.0.0.1:8741'},
                    query='tenant=' + self.a, environ_extra=extra)

    def denied(self, cookie, **extra):
        resp = self.get(cookie, **extra)
        self.assertEqual(resp.code, 200)
        self.assertIn(b"Access settings aren't set up for this login", resp.body)
        self.assertNotIn(b'/private/canary', resp.body)

    def bind(self):
        self.app.access_host = '127.0.0.1:8741'
        result = self.command('access-bind', self.a, self.owner)
        self.assertIn(self.owner + ' owner', result)

    def login_cookie(self):
        return 'tlm_session=' + form_cookie(self.login('owner', 'a long new password 1', addr='127.0.0.2'), 'tlm_session')

    def test_unbound(self):
        self.app.access_host = '127.0.0.1:8741'
        self.denied(self.cookie)

    def test_other_viewers(self):
        self.bind()
        self.denied(self.viewer(self.a, 'peer'))

    def test_other_tenant(self):
        self.bind()
        self.denied(self.viewer(self.tenant('two')['tenant'], 'outside'))

    def test_binding_change(self):
        peer = self.viewer(self.a, 'peer')
        self.bind()
        for cookie in (peer, self.cookie):
            self.assertEqual(self.get(cookie).headers['Location'], '/login')
        current = self.login_cookie()
        self.assertIn(b'No snapshot', self.get(current).body)
        self.command('access-bind', self.a, self.viewer_id('peer'))
        self.assertEqual(self.get(current).headers['Location'], '/login')
        self.denied(self.login_cookie())

    def test_bound_only_on_local_listener(self):
        self.bind()
        cookie = self.login_cookie()
        self.denied(cookie, REMOTE_ADDR='192.0.2.1')
        self.denied(cookie, HTTP_X_FORWARDED_FOR='127.0.0.1')
        self.app.access_host = None
        self.denied(cookie)

    def test_not_by_login_or_other_tenant(self):
        self.assertIn(self.owner + ' owner', self.command('viewer', 'list', self.a))
        for tenant, viewer in [(self.a, 'owner'), (self.tenant('two')['tenant'], self.owner)]:
            with self.assertRaises(SystemExit):
                self.command('access-bind', tenant, viewer)

    def test_explicit_direct_listener_only(self):
        from unittest.mock import patch
        from telemetry.cli import parser, cmd_serve
        argv = ['--data', self.data_dir, 'serve', '--local-access', '--insecure-dev']
        seen = []

        def fake(app, host, port):
            seen.append(app.access_host)

        with patch.dict('os.environ', {'TELEMETRY_PUBLIC_URL': ''}):
            with self.assertRaises(SystemExit):
                cmd_serve(parser().parse_args(argv), io.StringIO(), runner=fake)
            argv.extend(['--host', '127.0.0.1', '--port', '8741'])
            cmd_serve(parser().parse_args(argv), io.StringIO(), runner=fake)
        self.assertEqual(seen, ['127.0.0.1:8741'])

    def test_export_and_read(self):
        import json
        import sqlite3
        from pathlib import Path
        from unittest.mock import patch
        from tools import access_export
        self.bind()
        home = Path(self.data_dir) / 'fixture'
        home.mkdir()
        secret = "PLANTED-Keychain-Token"
        db = sqlite3.connect(str(home / 'state.sqlite3'))
        db.execute('CREATE TABLE identity(id TEXT, data TEXT)')
        db.execute("INSERT INTO identity VALUES('employee-1', ?)", (json.dumps(dict(name='Ada', secret=secret)),))
        db.execute('CREATE TABLE access_grants(data TEXT)')
        for path, revoked in [('/private/canary<&>', None), ('/old', 'yesterday')]:
            db.execute('INSERT INTO access_grants VALUES(?)', (json.dumps(dict(
                mode='read', path=path, purpose=secret, revoked_at=revoked)),))
        db.commit()
        db.close()
        original = sqlite3.connect
        opened = []

        def connect(url, **kw):
            self.assertTrue(kw['uri'])
            self.assertTrue(url.endswith('?mode=ro'))
            opened.append(url)
            return original(url, **kw)

        with patch.object(sqlite3, 'connect', connect), patch.object(access_export, 'saved_mode', return_value='host-account'):
            access_export.main(['--data', self.data_dir, self.a, str(home)])
        self.assertEqual(len(opened), 2)
        path = Path(self.data_dir) / 'tenants' / (self.a + '.access.json')
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        cookie = self.login_cookie()
        html = self.get(cookie).body
        for data in (path.read_bytes(), html):
            self.assertIn(b'/private/canary', data)
            self.assertNotIn(secret.encode(), data)
            self.assertNotIn(b'/old', data)
        for expected in (b'Full access', b'Ada', b'&lt;&amp;&gt;', b'Secrets', b'Mail', b'Browser'):
            self.assertIn(expected, html)
        self.denied(self.viewer(self.tenant('two')['tenant'], 'outside'))
        status = call(self.app, 'GET', '/', headers={'Cookie': cookie, 'Host': '127.0.0.1:8741'})
        self.assertIn(b'href="/access"', status.body)
        path.chmod(0o644)
        self.assertIn(b'No snapshot', self.get(cookie).body)
        self.control.delete_tenant(self.a)
        self.assertFalse(path.exists())
