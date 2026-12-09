"""Opt-in per-device Healthchecks worker. No remote calls on import."""
import json
import os
import time
import uuid
from contextlib import closing
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.error import HTTPError


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class HealthchecksClient:
    def __init__(self, key):
        self.key = key
        self.opener = build_opener(NoRedirect())

    def api(self, path, payload=None):
        req = Request('https://healthchecks.io/api/v3/' + path,
                      data=None if payload is None else json.dumps(payload).encode(),
                      headers={'X-Api-Key': self.key, 'Content-Type': 'application/json'},
                      method='GET' if payload is None else 'POST')
        with self.opener.open(req, timeout=5) as response:
            return json.loads(response.read(1024 * 1024))

    def ping(self, check_id):
        check_id = str(uuid.UUID(check_id))
        req = Request('https://hc-ping.com/' + check_id, data=b'', method='POST')
        with self.opener.open(req, timeout=5) as response:
            response.read(64)


class DeviceAlerts:
    def __init__(self, registry, client, clock=time.time):
        self.registry, self.client, self.clock = registry, client, clock
        with closing(registry._connect()) as db, db:
            db.execute('''CREATE TABLE IF NOT EXISTS device_alerts (
                asset_id TEXT PRIMARY KEY, slug TEXT NOT NULL UNIQUE,
                check_id TEXT, label TEXT, last_forwarded REAL,
                state TEXT NOT NULL DEFAULT 'pending', error TEXT,
                retry_at REAL NOT NULL DEFAULT 0)''')

    def _row(self, asset_id):
        with closing(self.registry._connect()) as db, db:
            db.execute('INSERT OR IGNORE INTO device_alerts(asset_id,slug) VALUES (?,?)',
                       (asset_id, 'elite-box-' + uuid.uuid4().hex))
            return dict(db.execute('SELECT * FROM device_alerts WHERE asset_id=?',
                                   (asset_id,)).fetchone())

    def _save(self, asset_id, **values):
        allowed = {'check_id','label','last_forwarded','state','error','retry_at'}
        assert set(values) <= allowed
        with closing(self.registry._connect()) as db, db:
            db.execute('UPDATE device_alerts SET '+','.join(k+'=?' for k in values)+' WHERE asset_id=?',
                       (*values.values(),asset_id))

    def public_devices(self):
        devices = self.registry.list_devices()
        with closing(self.registry._connect()) as db:
            status = {r['asset_id']: dict(r) for r in db.execute(
                'SELECT asset_id,state,error FROM device_alerts')}
        for d in devices:
            r = status.get(d['asset_id'], {})
            d['alert_state'] = r.get('state','pending')
            d['alert_error'] = r.get('error')
        return devices

    def tick(self):
        channels = None
        for d in self.registry.list_devices():
            asset = d['asset_id']
            r = self._row(asset)
            now = self.clock()
            if r['retry_at'] > now:
                continue
            try:
                if not d['authorized']:
                    # A lost create response may have left a remote check. Recover by owned slug.
                    if not r['check_id'] and r['state'] != 'paused':
                        matches = self.client.api('checks/?slug='+r['slug'])['checks']
                        if len(matches) > 1:
                            raise ValueError('ambiguous check')
                        if matches:
                            r['check_id'] = str(uuid.UUID(matches[0]['uuid']))
                            self._save(asset, check_id=r['check_id'])
                    if r['check_id'] and r['state'] != 'paused':
                        self.client.api('checks/'+r['check_id']+'/pause', {})
                    self._save(asset, state='paused', error=None, retry_at=0)
                    continue
                label = ('Elite Network - '+asset+' - '+d['venue_name']+
                         (' / '+d['location'] if d['location'] else ''))[:100]
                if not r['check_id'] or r['label'] != label:
                    if channels is None:
                        channels = ','.join(str(uuid.UUID(c['id'])) for c in
                            self.client.api('channels/')['channels'] if c['kind']=='email')
                    if not channels:
                        raise ValueError('no email integration')
                    config = {'name':label,'slug':r['slug'],'unique':['slug'],
                              'tags':'elite-managed-device','timeout':60,'grace':120,
                              'channels':channels,'methods':'POST','manual_resume':False}
                    response = self.client.api('checks/',config)
                    check_id = str(uuid.UUID(response['uuid']))
                    if response.get('slug') != r['slug']:
                        raise ValueError('unexpected check identity')
                    if r['check_id'] and r['check_id'] != check_id:
                        # Recreated check needs a new first ping.
                        r['last_forwarded'] = None
                    r['check_id'] = check_id
                    self._save(asset, check_id=check_id,label=label,last_forwarded=r['last_forwarded'])
                # Only fresh, not-yet-forwarded authenticated connectivity (heartbeat
                # or successful protected TV-state response) arms/refreshes a check.
                seen = d['last_seen']
                if seen is not None and 0 <= self.clock()-seen <= 45 and (
                    r['last_forwarded'] is None or seen > r['last_forwarded']):
                    self.client.ping(r['check_id'])
                    r['last_forwarded'] = seen
                    self._save(asset,last_forwarded=seen)
                self._save(asset,state='monitoring' if seen is not None and r['last_forwarded'] is not None else 'waiting',error=None,retry_at=0)
            except Exception as exc:
                # Never expose keys, ping URLs, or exception bodies to the Monitor.
                error = ('Healthchecks HTTP '+str(exc.code) if isinstance(exc, HTTPError)
                         else 'Healthchecks request or configuration failed')
                self._save(asset,state='error',error=error,retry_at=self.clock()+60)

    def worker(self):
        while True:
            try:
                self.tick()
            except Exception:
                print('Elite device alert worker: local monitoring error; retrying.',flush=True)
            time.sleep(10)


def configure_device_alerts(registry):
    if registry is None or os.environ.get('ELITE_DEVICE_ALERTS_ENABLED') != '1':
        return None
    key = os.environ.get('ELITE_HEALTHCHECKS_API_KEY','').strip()
    if not key:
        print('Elite device alerts enabled but API key missing.',flush=True)
        return None
    return DeviceAlerts(registry, HealthchecksClient(key))
