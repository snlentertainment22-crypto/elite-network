"""Step 47D source checks; browser and running server tests are separate."""
import ast
from pathlib import Path
import unittest

ROOT=Path(__file__).resolve().parent
HTML=(ROOT/'web/player.html').read_text(encoding='utf-8')
MAIN=(ROOT/'main.py').read_text(encoding='utf-8')

class MobileAccessSourceTests(unittest.TestCase):
    def test_flag_server_template(self):
        self.assertIn('"__ELITE_PLAYER_CODE_UI__", "true" if self._elite_device_mode() else "false"', MAIN)
        self.assertEqual(HTML.count('__ELITE_PLAYER_CODE_UI__'),1)
    def test_code_field(self):
        self.assertIn('id="eliteAccessCode" maxlength="8"',HTML)
        self.assertIn('23456789ABCDEFGHJKLMNPQRSTUVWXYZ',HTML)
    def test_qr_link_parsing(self):
        self.assertIn("params.getAll('code')",HTML)
        self.assertIn("params.getAll('game')",HTML)
        self.assertIn("['blitz','mini'].includes(games[0])",HTML)
    def test_url_cleanup(self):
        self.assertIn("params.delete('code');params.delete('game');",HTML)
        self.assertIn('history.replaceState',HTML)
        self.assertIn('name="referrer" content="no-referrer"',HTML)
    def test_manual_and_qr_payload(self):
        self.assertIn('payload.access_code=accessCode',HTML)
        self.assertIn('payload.access_game=elitePendingAccess.game',HTML)
    def test_rejoin_credentials(self):
        self.assertIn('payload.device_token=deviceToken',HTML)
        self.assertIn('payload.server_session_id=serverSessionId',HTML)
    def test_pending_code_lifecycle(self):
        self.assertIn('sessionStorage.removeItem(eliteAccessStorageKey)',HTML)
        self.assertIn("clearElitePendingAccess();eliteAccessCode.value=''",HTML)
    def test_no_daily_word_or_join_enforcement(self):
        ast.parse(MAIN)
        self.assertIn('if path == "/daily-word":',MAIN)
        self.assertIn('payload.get("team_name", ""), client_id=payload.get("client_id", "")',MAIN)

if __name__=='__main__': unittest.main()
