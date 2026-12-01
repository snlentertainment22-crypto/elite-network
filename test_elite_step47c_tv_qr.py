"""Exercise actual handler methods with isolated controller/engine dependencies."""
import ast
import io
import json
import os
import threading
import unittest
from http import HTTPStatus
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse, urlencode
import qrcode
from elite_game_access_lifecycle import GameAccessLifecycle

ROOT = Path(__file__).resolve().parent
TREE = ast.parse((ROOT / 'main.py').read_bytes())
HANDLER = next(x for x in TREE.body if isinstance(x, ast.ClassDef) and x.name == 'EliteRequestHandler')
METHODS = {x.name: x for x in HANDLER.body if isinstance(x, ast.FunctionDef)}

class QRTests(unittest.TestCase):
    def setUp(self):
        self.access = GameAccessLifecycle()
        self.b = self.access.blitz.select('blitz|event')
        self.m = self.access.mini.select('mini|event')
        self.encoded = []
        self.ctrl = SimpleNamespace(lock=threading.RLock(), player_access=self.access,
                                    tick=lambda: None, get_snapshot=lambda: {'mini_game': {}})
        self.ns = dict(NETWORK_CONTROL=self.ctrl, HTTPStatus=HTTPStatus, io=io, os=os,
                       urlparse=urlparse, parse_qs=parse_qs, urlencode=urlencode,
                       get_player_join_url=lambda: 'https://example.test/player',
                       qrcode=SimpleNamespace(make=self.make_qr),
                       ENGINE=SimpleNamespace(get_public_state=lambda *args: {'screen':'category','question':{'question':'hidden','choices':['x']},'team':None}))
        names = ['do_GET','_elite_tv_join_qr_state_locked','_elite_serve_tv_join_qr', '_elite_player_network_state', '_elite_locked_answer_receipt']
        # Preserve staticmethod decorators by compiling a class.
        cls = ast.ClassDef(name='Handler', bases=[], keywords=[], body=[METHODS[n] for n in names], decorator_list=[])
        exec(compile(ast.fix_missing_locations(ast.Module(body=[cls],type_ignores=[])), 'handler', 'exec'), self.ns)
        self.h=self.ns['Handler']()
        self.h._elite_device_mode=lambda: True
        self.h._elite_tv_access=lambda: {'access_type':'registered_device'}
        self.h._send_json=lambda data,status=HTTPStatus.OK: (status,data)
        self.h._send_bytes=lambda data,content_type,status=HTTPStatus.OK: (status,content_type,data)
    def make_qr(self,url):
        self.encoded.append(url)
        return qrcode.make(url)
    def get(self,path):
        self.h.path=path
        return self.h.do_GET()
    def qr(self,kind,epoch):
        return '/api/tv/join-qr.png?'+urlencode({'kind':kind,'epoch':epoch})
    def test_public_state_no_code(self):
        status,data=self.get('/api/state')
        self.assertEqual(status,200)
        self.assertNotIn('tv_join_qr',data['state'])
        self.assertNotIn(self.b.code,json.dumps(data))
        self.assertNotIn(self.m.code,json.dumps(data))
    def test_authorized_tv_state(self):
        status,data=self.get('/api/tv/state')
        self.assertEqual(status,200)
        self.assertEqual(data['state']['tv_join_qr']['blitz'],{'url':self.qr('blitz',self.b.epoch),'code':self.b.code})
        self.assertEqual(data['state']['tv_join_qr']['mini']['code'],self.m.code)
    def test_unauthorized_tv_state(self):
        self.h._elite_tv_access=lambda: None
        self.assertEqual(self.get('/api/tv/state')[0],403)
    def test_unauthorized_qr(self):
        self.h._elite_tv_access=lambda: None
        self.assertEqual(self.get(self.qr('blitz',self.b.epoch))[0],403)
        self.assertEqual(self.encoded,[])
    def test_qr_payload_separate_games(self):
        for kind,admission in [('blitz',self.b),('mini',self.m)]:
            status,mime,png=self.get(self.qr(kind,admission.epoch))
            self.assertEqual((status,mime),(200,'image/png'))
            self.assertTrue(png.startswith(b'\x89PNG\r\n\x1a\n'))
            self.assertEqual(parse_qs(urlparse(self.encoded[-1]).query),{'game':[kind],'code':[admission.code]})
    def test_expiry_and_cross_game(self):
        self.assertEqual(self.get(self.qr('mini',self.b.epoch))[0],404)
        self.access.blitz.select(None)
        self.assertEqual(self.get(self.qr('blitz',self.b.epoch))[0],404)
        self.assertEqual(self.get(self.qr('mini',self.m.epoch))[0],200)
    def test_rotation(self):
        new=self.access.blitz.select('blitz|new')
        self.assertEqual(self.get(self.qr('blitz',self.b.epoch))[0],404)
        self.assertEqual(self.get(self.qr('blitz',new.epoch))[0],200)
    def test_invalid_request(self):
        for path in ['/api/tv/join-qr.png','/api/tv/join-qr.png?kind=x&epoch=x',self.qr('blitz',self.b.epoch)+'&kind=mini']:
            self.assertEqual(self.get(path)[0],400)
    def test_legacy_public_qr_has_no_code(self):
        self.assertEqual(self.get('/join-qr.png')[0],200)
        self.assertEqual(self.encoded,['https://example.test/player'])
    def test_local_mode_legacy_only(self):
        self.h._elite_device_mode=lambda: False
        self.assertEqual(self.get(self.qr('blitz',self.b.epoch))[0],403)
        self.assertNotIn('tv_join_qr',self.get('/api/state')[1]['state'])
    def test_tv_markup(self):
        html=(ROOT/'web/tv.html').read_text()
        self.assertEqual(html.count('data-elite-game-qr="mini"'),2)
        self.assertEqual(html.count('data-elite-game-qr="blitz"'),2)
        self.assertIn('updateEliteGameQr(d.state)',html)
        self.assertIn("if(img.getAttribute('src')!==url)",html)
        self.assertNotIn('src="/join-qr.png"',html)

if __name__=='__main__': unittest.main(verbosity=2)
