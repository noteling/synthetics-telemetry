"""Owner-side integration test: python3 -m tools.check_access with Synthetics installed.
Uses disposable homes and no network or live executors.
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from telemetry.store import Control
from synthetics.store import Store
from synthetics import runtime, brainconfig

def check(td):
    root = Path(td).resolve()
    data = root / 'portal'
    db = Control(str(data))
    tenant = db.add_tenant('demo')
    db.add_viewer(tenant, 'fixture')
    viewer, = dict(db.active_viewers(tenant))
    homes = []
    for name in ('Claude', 'Codex', 'Configured'):
        home = root / name
        homes.append(home)
        with Store(home) as store:
            store.initialize(name, "developer")
            store.access_grant(root / 'folder', 'write', 'PLANTED-purpose', 'fixture')
        cfg = dict(claude=sys.executable, model='claude-opus-5-5', budget=100, timeout=600, poll=2,
                   retry=60, daily_limit=0, limit_notify=None, limit_allow=[])
        if name == 'Codex':
            cfg.update(brain='codex', claude='', model='', codex=sys.executable)
        if name == 'Configured':
            path = root / 'brain.json'
            path.write_text(json.dumps(dict(version=1, executor=dict(adapter='codex-cli', executable=sys.executable,
                 sandbox='host-account'), connection=dict(protocol='openai-responses', model='company-engineering',
                 base_url='https://gateway.example/v1', auth=dict(type='bearer-env', variable='PLANTED_TOKEN')))))
            cfg.update(brain='configured', claude='', model='company-engineering', brain_config=str(path),
                       brain_config_sha256=brainconfig.load(path).fingerprint)
        (home / runtime.CONFIG_FILE).write_text(json.dumps(cfg))
        assert runtime._read(home / runtime.CONFIG_FILE, None)[0] is not None
    cmd = ['sh', 'tools/bind-access.sh', data, tenant, viewer, *homes]
    env = dict(os.environ, PYTHON=sys.executable)
    out = subprocess.check_output(cmd, timeout=15, env=env, text=True)
    assert viewer + ' fixture' in out
    snap = (data / 'tenants' / (tenant+'.access.json')).read_text()
    assert 'PLANTED' not in snap
    cards = json.loads(snap)['cards']
    modes = [c['mode'] for c in cards]
    print('modes:', modes)
    assert modes == ['host-account', 'workspace-write', 'host-account']
    assert all(c['folders']['write'] == [str(root / 'folder')] for c in cards)
    assert subprocess.run(cmd + [root / 'missing'], timeout=15, env=env, capture_output=True).returncode == 1
    assert not db.conn.execute('select * from access_reader').fetchall()
    db.close()
    print('binding, modes, grant, redaction, failure unbind OK')


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        check(directory)
