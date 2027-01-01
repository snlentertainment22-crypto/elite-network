"""Behavioral gate/handler tests with the actual engine's join/identity methods.
Does not start the production scheduler or exercise a physical browser."""
import ast
import hashlib
import secrets
import threading
import time
import unittest
from types import SimpleNamespace
from pathlib import Path
from http import HTTPStatus
from urllib.parse import urlparse
from elite_game_access_lifecycle import GameAccessLifecycle
from elite_player_admission import PlayerAdmissionGate, AdmissionDenied, FailedCodeLimiter, PLAYER_ACTIONS

ROOT=Path(__file__).resolve().parent
TREE=ast.parse((ROOT/'main.py').read_bytes())
def extract_class(name, methods, ns):
    original=next(x for x in TREE.body if isinstance(x,ast.ClassDef) and x.name==name)
    body=[x for x in original.body if isinstance(x,ast.FunctionDef) and x.name in methods]
    cls=ast.ClassDef(name=name,bases=[],keywords=[],body=body,decorator_list=[])
    exec(compile(ast.fix_missing_locations(ast.Module(body=[cls],type_ignores=[])),name,'exec'),ns)
    return ns[name]

class AdmissionTests(unittest.TestCase):
    def setUp(self):
        self.access=GameAccessLifecycle(); self.gate=PlayerAdmissionGate(self.access)
        self.b=self.access.blitz.select('blitz|event'); self.m=self.access.mini.select('mini|standalone|1')
        cls=extract_class('GameEngine',{'join_team','_authorized_team_locked','_player_action_window_locked'},dict(time=time,secrets=secrets,hashlib=hashlib))
        self.engine=cls(); e=self.engine
        e.lock=threading.RLock(); e.teams={}; e.server_session_id='session'; e.next_team_number=1
        e.current_question_index=0; e.screen='question'; e.timer_running=True; e.timer_started_monotonic=123.0
        e._next_eligible_question_index_locked=lambda:0; e._record_real_interaction_locked=lambda team:None; e._touch=lambda:None
        self.data={'team_name':'Team A','client_id':'client-A'}
    def join(self,code=None,kind=None,**kw):
        d={**self.data,**kw}
        if code is not None:d['access_code']=code
        if kind is not None:d['access_game']=kind
        return self.gate.join(self.engine,d)
    def cred(self,team):
        return {'team_id':team['id'],'device_token':team['device_token'],'server_session_id':self.engine.server_session_id}
    def test_missing_and_wrong_code(self):
        for code in (None,'wrong',{},'A'*400):
            with self.assertRaises(AdmissionDenied):self.join(code)
        self.assertEqual(self.engine.teams,{})
    def test_qr_kind_must_match(self):
        with self.assertRaises(AdmissionDenied):self.join(self.b.code,'mini')
        t=self.join(self.b.code,'blitz'); self.assertTrue(self.gate.allows('blitz','session',t['id']))
    def test_manual_code(self):
        t=self.join(self.m.code.lower()); self.assertTrue(self.gate.allows('mini','session',t['id']))
        self.assertFalse(self.gate.allows('blitz','session',t['id']))
    def test_stolen_client_id_does_not_reveal_credentials(self):
        t=self.join(self.b.code)
        for supplied in ({},{'team_id':t['id'],'device_token':'wrong','server_session_id':'session'}):
            with self.assertRaises(AdmissionDenied):self.join(self.b.code,**supplied)
        self.assertEqual(len(self.engine.teams),1)
    def test_original_credential_reconnects_without_code(self):
        t=self.join(self.b.code); again=self.join(**self.cred(t))
        self.assertEqual(again['id'],t['id']); self.assertEqual(again['device_token'],t['device_token'])
    def test_reconnect_after_expiry_requires_new_code(self):
        t=self.join(self.b.code); nxt=self.access.blitz.select('blitz|next')
        for old in (None,self.b.code):
            with self.assertRaises(AdmissionDenied):self.join(old,**self.cred(t))
        self.assertEqual(self.join(nxt.code,**self.cred(t))['id'],t['id'])
    def test_separate_standalone_mini_cannot_play_blitz(self):
        t=self.join(self.m.code); c=self.cred(t)
        for path in ('/api/answer','/api/wager','/api/final'):
            with self.assertRaises(AdmissionDenied):self.gate.require(self.engine,c,path,False)
        self.gate.require(self.engine,c,'/api/mini-answer',True)
    def test_blitz_waiting_during_unrelated_mini(self):
        t=self.join(self.b.code); c=self.cred(t)
        self.assertEqual(self.gate.status('session',t['id'],True),'waiting')
        with self.assertRaises(AdmissionDenied):self.gate.require(self.engine,c,'/api/mini-answer',True)
    def test_paired_lead_in_preserves_blitz_registration(self):
        t=self.join(self.b.code); self.access.mini.select('mini|lead-in|event')
        self.gate.require(self.engine,self.cred(t),'/api/mini-answer',True)
        self.access.mini.select(None); self.gate.require(self.engine,self.cred(t),'/api/answer',False)
    def test_late_lead_in_join_registers_for_blitz(self):
        m=self.access.mini.select('mini|lead-in|event'); t=self.join(m.code,'mini')
        self.assertTrue(self.gate.allows('blitz','session',t['id']))
        self.access.mini.select(None); self.gate.require(self.engine,self.cred(t),'/api/wager',False)
    def test_credential_and_membership_both_required(self):
        t=self.engine.join_team('legacy',client_id='old'); c=self.cred(t)
        for path in PLAYER_ACTIONS-{'/api/join'}:
            with self.assertRaises(AdmissionDenied):self.gate.require(self.engine,c,path,True)
        a=self.join(self.b.code)
        with self.assertRaises(AdmissionDenied):self.gate.require(self.engine,{**self.cred(a),'device_token':'bad'},'/api/answer',False)
    def test_rate_limit_client_and_global(self):
        clock=[0]; lim=FailedCodeLimiter(clock=lambda:clock[0],global_limit=3,client_limit=2)
        lim.fail('a');lim.fail('a')
        with self.assertRaises(AdmissionDenied) as ctx:lim.check('a')
        self.assertEqual(ctx.exception.status,429)
        lim.fail('b')
        with self.assertRaises(AdmissionDenied):lim.check('c')
        clock[0]=61;lim.check('a');self.assertEqual(len(lim.failures),0)
    def test_admitted_play_unaffected_by_rate_limit(self):
        t=self.join(self.b.code); self.gate.limiter.global_limit=1; self.gate.limiter.fail('other')
        self.gate.require(self.engine,self.cred(t),'/api/answer',False)
        self.join(**self.cred(t))
    def test_handler_dispatch_rejects_all_unadmitted(self):
        ctrl=SimpleNamespace(lock=threading.RLock(),tick=lambda:None,player_admission=self.gate,mini_game=SimpleNamespace(active=False),active_event_instance="event")
        ns=dict(NETWORK_CONTROL=ctrl,ENGINE=self.engine,AdmissionDenied=AdmissionDenied,HTTPStatus=HTTPStatus,PLAYER_ACTIONS=PLAYER_ACTIONS,urlparse=urlparse)
        H=extract_class('EliteRequestHandler',{'do_POST','_elite_dispatch_player_action','_elite_player_action'},ns)
        h=H(); h._elite_device_mode=lambda:True;h._send_json=lambda d,status=200:(status,d)
        h.headers={'Content-Length':'10'};h._read_json_body=lambda:dict(self.data)
        for path in PLAYER_ACTIONS:
            h.path=path;self.assertEqual(h.do_POST()[0],403,path)
        h.path='/api/join';h._read_json_body=lambda:{**self.data,'access_code':self.b.code}
        status,data=h.do_POST();self.assertEqual(status,200);self.assertTrue(data['ok'])
        self.engine.submit_answer=lambda *args,**kw:{'choice_index':0,'correct':True}
        h._elite_locked_answer_receipt=lambda v:{'choice_index':v['choice_index']}
        h.path='/api/answer'; old_window=self.engine._player_action_window_locked()
        h._read_json_body=lambda:{**self.cred(data['team']),'choice_index':0}
        self.assertEqual(h.do_POST()[0],409)
        h._read_json_body=lambda:{**self.cred(data['team']),'choice_index':0,'player_action_window':old_window}
        self.assertEqual(h.do_POST(),(200,{'ok':True,'response':{'choice_index':0}}))
        self.engine.current_question_index+=1
        self.assertEqual(h.do_POST()[0],409)
        self.engine.current_question_index-=1; self.engine.timer_started_monotonic+=1
        self.assertEqual(h.do_POST()[0],409)
        h._read_json_body=lambda:{**self.cred(data['team']),'choice_index':0,'player_action_window':self.engine._player_action_window_locked()}
        self.assertEqual(h.do_POST()[0],200)
        self.access.blitz.select(None);self.assertEqual(h.do_POST()[0],403)
        h._elite_device_mode=lambda:False;h.path='/api/join';h._read_json_body=lambda:{'team_name':'Local','client_id':'local'}
        self.assertEqual(h.do_POST()[0],200)
    def test_daily_word_dispatch_is_independent(self):
        ns=dict(urlparse=urlparse,HTTPStatus=HTTPStatus,NETWORK=SimpleNamespace(now=lambda:0),daily_word=SimpleNamespace(play=lambda *a:{'ok':'daily'}))
        H=extract_class('EliteRequestHandler',{'do_POST'},ns);h=H();h.path='/api/daily-word';h.headers={'Content-Length':'10'}
        h._read_json_body=lambda:{};h._send_json=lambda d,status=200:(status,d)
        self.assertEqual(h.do_POST(),(200,{'ok':True,'puzzle':{'ok':'daily'}}))
    def test_ui_and_server_wiring(self):
        p=(ROOT/'web/player.html').read_text(); t=(ROOT/'web/tv.html').read_text(); m=(ROOT/'main.py').read_text()
        self.assertIn("state.player_access_status==='code_required'",p); self.assertIn("state.player_access_status==='waiting'",p)
        self.assertIn("CODE: '+code",t); self.assertIn('access_scope="mini|" + slot',m)
        self.assertIn('or not self.player_access.blitz.allows(session, team_id)',m)

if __name__=='__main__':unittest.main(verbosity=2)
