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

if __name__ == "__main__": unittest.main(verbosity=2)
