import unittest
from elite_player_access import PlayerAccess, ALPHABET, CODE_LENGTH


class PlayerAccessTests(unittest.TestCase):
    def setUp(self):
        self.access = PlayerAccess()

    def test_closed(self):
        self.assertIsNone(self.access.current())
        self.assertIsNone(self.access.verify_code('ABCDEFGH'))
        self.assertFalse(self.access.admit('epoch','session','team'))
        self.assertFalse(self.access.allows('session','team'))

    def test_format(self):
        a = self.access.select('blitz|2026-12-01T18:00')
        self.assertEqual(len(a.code), CODE_LENGTH)
        self.assertTrue(set(a.code) <= set(ALPHABET))
        self.assertNotIn(a.code, repr(a))

    def test_stable_scope(self):
        a = self.access.select('blitz')
        self.assertIs(self.access.select('blitz'), a)
        self.assertEqual(self.access.verify_code(' '+a.code.lower()+' '), a.epoch)

    def test_bad_inputs(self):
        self.access.select('mini')
        for bad in [None, 123, {}, [], '', 'é'*8, 'A'*1000, '00000000']:
            self.assertIsNone(self.access.verify_code(bad))

    def test_verified_admission_and_reconnect(self):
        a = self.access.select('mini')
        epoch = self.access.verify_code(a.code)
        self.assertTrue(self.access.admit(epoch,'session','team'))
        self.assertTrue(self.access.allows('session','team'))
        self.assertFalse(self.access.allows('session','other'))
        self.assertFalse(self.access.allows('other','team'))
        self.assertFalse(self.access.admit('wrong','session','other'))

    def test_transition_revokes(self):
        a = self.access.select('mini1')
        self.access.admit(a.epoch,'session','team')
        b = self.access.select('mini2')
        self.assertNotEqual(a.epoch,b.epoch)
        self.assertNotEqual(a.code,b.code)
        self.assertIsNone(self.access.verify_code(a.code))
        self.assertFalse(self.access.admit(a.epoch,'session','team'))
        self.assertFalse(self.access.allows('session','team'))

    def test_close_and_reopen(self):
        a = self.access.select('blitz')
        self.access.admit(a.epoch,'session','team')
        self.assertIsNone(self.access.select(None))
        self.assertFalse(self.access.allows('session','team'))
        b = self.access.select('blitz')
        self.assertNotEqual(a.epoch,b.epoch)
        self.assertNotEqual(a.code,b.code)

    def test_invalid_membership(self):
        a = self.access.select('mini')
        for invalid in [None, [], {}, '', 3]:
            self.assertFalse(self.access.admit(a.epoch, invalid, 'team'))
            self.assertFalse(self.access.admit(a.epoch, 'session', invalid))
            self.assertFalse(self.access.allows(invalid, 'team'))
            self.assertFalse(self.access.allows('session', invalid))

    def test_restart_rejects_old_epoch(self):
        a = self.access.select('blitz')
        other = PlayerAccess()
        b = other.select('blitz')
        self.assertNotEqual(a.epoch,b.epoch)
        self.assertFalse(other.admit(a.epoch,'session','team'))

    def test_scope_validation(self):
        for value in ['', ' ', 2, {}]:
            with self.assertRaises(ValueError):
                self.access.select(value)


if __name__ == '__main__':
    unittest.main(verbosity=2)
