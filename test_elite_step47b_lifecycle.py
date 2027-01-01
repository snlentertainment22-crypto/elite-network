import ast
import unittest
from pathlib import Path
from elite_game_access_lifecycle import GameAccessLifecycle, standalone_scope

START = "2026-12-01T18:00:00-06:00"
EVENT = {"kind": "elite_blitz", "id": "regular", "start_iso": START}
INSTANCE = "regular|" + START
MINI_START = "2026-12-01T15:05:00-06:00"
MINI = standalone_scope(MINI_START)

class LifecycleTests(unittest.TestCase):
    def setUp(self):
        self.a = GameAccessLifecycle()

    def lead(self, phase="join", mini=None):
        self.a.sync({"lead_in_phase":phase,"lead_in_next_event":EVENT},None,mini)

    def signup(self, seconds=300, gap=None):
        self.a.sync({"network_on_air":True,"program":{"kind":"channel"},
                     "standalone_mini_signup":{"start_iso":MINI_START,"seconds_until":seconds},
                     "next_event":{"seconds_until":gap}},None,None)

    def test_blitz_stable_from_signup_to_launch(self):
        self.lead(); b=self.a.blitz.current()
        self.lead("mini_game","mini|lead-in|1")
        self.lead("teams_ready")
        self.a.sync({},INSTANCE,None)
        self.assertIs(b,self.a.blitz.current())

    def test_overlap_independent(self):
        self.lead(); b=self.a.blitz.current()
        self.a.blitz.admit(b.epoch,"session","team")
        self.lead("mini_game","mini|run|1"); m=self.a.mini.current()
        self.assertIsNotNone(m)
        self.assertIsNone(self.a.mini.verify_code(b.code))
        self.assertFalse(self.a.mini.allows("session","team"))
        self.a.mini.admit(m.epoch,"session","team")
        self.lead("teams_ready")
        self.assertIsNone(self.a.mini.current())
        self.assertTrue(self.a.blitz.allows("session","team"))

    def test_standalone_signup_to_active(self):
        self.signup(); m=self.a.mini.current()
        self.a.mini.admit(m.epoch,"session","team")
        self.a.sync({},None,MINI)
        self.assertIs(m,self.a.mini.current())
        self.assertTrue(self.a.mini.allows("session","team"))
        self.a.sync({},None,None)
        self.assertFalse(self.a.mini.allows("session","team"))
        self.assertIsNone(self.a.mini.current())

    def test_no_signup_before_window(self):
        self.signup(301); self.assertIsNone(self.a.mini.current())

    def test_no_signup_when_too_close_to_blitz(self):
        self.signup(120,200); self.assertIsNone(self.a.mini.current())

    def test_manual_restart_rotates(self):
        self.a.sync({},None,"mini|run|1"); first=self.a.mini.current()
        self.a.sync({},None,"mini|run|2")
        self.assertIsNone(self.a.mini.verify_code(first.code))

    def test_clock_jump_revokes_both(self):
        self.lead("mini_game","mini|run|1"); b=self.a.blitz.current(); m=self.a.mini.current()
        self.a.close(); self.lead("mini_game","mini|run|1")
        self.assertNotEqual(b.epoch,self.a.blitz.current().epoch)
        self.assertNotEqual(m.epoch,self.a.mini.current().epoch)

    def test_completed_blitz_not_reopened(self):
        self.lead(); self.a.sync({},INSTANCE,None)
        self.a.sync({"lead_in_phase":"join","lead_in_next_event":EVENT},None,None,{INSTANCE})
        self.assertIsNone(self.a.blitz.current())

    def test_blitz_start_closes_mini(self):
        self.lead("mini_game","mini|run|1")
        self.a.sync({},INSTANCE,"mini|run|1")
        self.assertIsNone(self.a.mini.current())
        self.assertIsNotNone(self.a.blitz.current())

    def test_off_air_closed(self):
        self.a.sync({"network_on_air":False,"standalone_mini_signup":{"start_iso":MINI_START,"seconds_until":10}},None,None)
        self.assertIsNone(self.a.mini.current())
        self.assertIsNone(self.a.blitz.current())

class IntegrationTests(unittest.TestCase):
    def test_controller_wiring(self):
        tree=ast.parse(Path(__file__).with_name("main.py").read_bytes())
        cls=next(x for x in tree.body if isinstance(x,ast.ClassDef) and x.name=="NetworkController")
        methods={x.name:ast.unparse(x) for x in cls.body if isinstance(x,ast.FunctionDef)}
        self.assertIn("self.player_access = GameAccessLifecycle()",methods["__init__"])
        self.assertIn("self.player_access.close()",methods["_reset_for_clock_jump_locked"])
        for method in ("tick","run_reaction_rush_now","run_gibberish_now","run_brain_warp_now","run_skee_ball_now"):
            self.assertIn("self._sync_player_access_locked(",methods[method])
        self.assertIn("access_scope=standalone_scope(scheduled['when'].isoformat())",methods["_maybe_start_auto_mini_locked"])
        self.assertNotIn("player_access",methods["get_snapshot"])

    def test_real_sync_method(self):
        import threading
        from types import SimpleNamespace
        tree=ast.parse(Path(__file__).with_name("main.py").read_bytes())
        cls=next(x for x in tree.body if isinstance(x,ast.ClassDef) and x.name=="NetworkController")
        method=next(x for x in cls.body if isinstance(x,ast.FunctionDef) and x.name=="_sync_player_access_locked")
        ns={}; exec(compile(ast.Module(body=[method],type_ignores=[]),"sync","exec"),ns)
        fake=SimpleNamespace(mini_game=SimpleNamespace(lock=threading.RLock(),active=True,access_scope="mini|run|1"),
                             player_access=GameAccessLifecycle(),active_event_instance=None,completed_event_instances=set(),
                             scheduler=SimpleNamespace(schedule={"channel":{}}))
        ns[method.name](fake,{"lead_in_phase":"mini_game","lead_in_next_event":EVENT})
        self.assertIsNotNone(fake.player_access.blitz.current())
        self.assertIsNotNone(fake.player_access.mini.current())
        fake.mini_game.active=False
        ns[method.name](fake,{"lead_in_phase":"teams_ready","lead_in_next_event":EVENT})
        self.assertIsNone(fake.player_access.mini.current())
        self.assertIsNotNone(fake.player_access.blitz.current())


class ScheduledHandoffTests(unittest.TestCase):
    """Exercise the actual scheduler at the sub-second start boundary."""
    def setUp(self):
        import hashlib
        import json
        import tempfile
        import threading
        import time
        from datetime import datetime, timedelta, timezone
        from zoneinfo import ZoneInfo
        from elite_player_admission import PlayerAdmissionGate
        from test_elite_step47e_admission import AdmissionTests

        root = Path(__file__).resolve().parent
        tree = ast.parse((root / 'main.py').read_bytes())
        names = {'NetworkScheduler', '_standalone_mini_slots_for_day', 'next_standalone_mini'}
        nodes = [n for n in tree.body if (
            isinstance(n, (ast.ClassDef, ast.FunctionDef)) and n.name in names
        ) or (isinstance(n, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id in {'STANDALONE_MINI_TYPES', 'STANDALONE_MINI_TITLES'}
            for t in n.targets))]
        ns = dict(datetime=datetime, timedelta=timedelta, timezone=timezone,
                  ZoneInfo=ZoneInfo, threading=threading, time=time, Path=Path,
                  json=json, hashlib=hashlib, BASE_DIR=root)
        exec(compile(ast.Module(body=nodes, type_ignores=[]), 'scheduler', 'exec'), ns)
        temp = tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        schedule = Path(temp.name) / 'schedule.json'
        schedule.write_text(json.dumps({'timezone':'America/Chicago',
            'events':[{'id':'regular','kind':'elite_blitz','start':'18:00','end':'19:00'}],
            'channel':{'lead_in_enabled':True}}))
        self.scheduler = ns['NetworkScheduler'](schedule)
        self.start = datetime.fromisoformat(START)
        self.delta = timedelta
        self.fixture = AdmissionTests(); self.fixture.setUp()
        self.engine = self.fixture.engine
        self.access = GameAccessLifecycle()
        self.gate = PlayerAdmissionGate(self.access)

    def snapshot(self, seconds_before):
        now = self.start - self.delta(seconds=seconds_before)
        self.scheduler._now_locked = lambda: now
        return self.scheduler.get_snapshot()

    def test_lead_in_admission_survives_final_fractional_second(self):
        self.access.sync(self.snapshot(400), None, 'mini|lead-in|' + INSTANCE)
        b, m = self.access.blitz.current(), self.access.mini.current()
        team = self.gate.join(self.engine, dict(team_name='Warmup', client_id='warmup',
                                              access_game='mini', access_code=m.code))
        session = self.engine.server_session_id
        self.access.sync(self.snapshot(2), None, None)
        for seconds in (0.999, 0.5, 0.001):
            base = self.snapshot(seconds)
            self.assertEqual(base['next_event']['seconds_until'], 0)
            self.assertEqual(base['lead_in_phase'], 'teams_ready')
            self.access.sync(base, None, None)
            self.assertIs(self.access.blitz.current(), b)
            self.assertTrue(self.access.blitz.allows(session, team['id']))
        base = self.snapshot(0)
        self.assertEqual(base['program']['kind'], 'elite_blitz')
        self.access.sync(base, INSTANCE, None)
        self.assertIs(self.access.blitz.current(), b)
        self.assertEqual(self.gate.status(session, team['id'], False), 'admitted')
        self.gate.require(self.engine, self.fixture.cred(team), '/api/answer', False)

    def test_blitz_signup_and_unrelated_arcade_remain_separate(self):
        self.access.sync(self.snapshot(500), None, 'mini|run|unrelated')
        b, m = self.access.blitz.current(), self.access.mini.current()
        team = self.gate.join(self.engine, dict(team_name='Trivia', client_id='trivia',
                                              access_game='blitz', access_code=b.code))
        arcade = self.gate.join(self.engine, dict(team_name='Arcade', client_id='arcade',
                                                access_game='mini', access_code=m.code))
        self.access.sync(self.snapshot(0.5), None, None)
        self.access.sync(self.snapshot(0), INSTANCE, None)
        session = self.engine.server_session_id
        self.assertTrue(self.access.blitz.allows(session, team['id']))
        self.assertFalse(self.access.blitz.allows(session, arcade['id']))
        self.assertIsNone(self.access.mini.current())
        self.access.close()
        self.assertFalse(self.access.blitz.allows(session, team['id']))

if __name__ == "__main__": unittest.main(verbosity=2)
