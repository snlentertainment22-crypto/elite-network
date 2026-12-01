"""Step 47A: event-scoped admission primitives. No HTTP or engine side effects.

The controller must call select() while holding its transition lock, before
checking admission or processing gameplay. Never pass client-supplied scope IDs
into select(). The code and epoch are private to authorized display / server.
"""
import hmac
import secrets
import threading
from dataclasses import dataclass, field

ALPHABET = '23456789ABCDEFGHJKLMNPQRSTUVWXYZ'
CODE_LENGTH = 8


@dataclass(frozen=True)
class Admission:
    scope: str
    epoch: str
    code: str = field(repr=False)


class PlayerAccess:
    """Exactly one live admission scope. Replacing/closing it revokes all grants.

    Grants are server-side membership markers, not player authentication.
    Bind them only after the engine has authenticated or created a team.
    Existing team/device-token authentication remains mandatory on every action.
    """
    def __init__(self):
        self._lock = threading.RLock()
        self._current = None
        self._members = set()
        self._previous_code = None

    def select(self, scope):
        """Select a trusted controller scope; None closes admissions.

        Repeated polls of the same scope do not rotate codes. A return to a
        previously closed scope receives a new epoch and code.
        """
        if scope is not None and (not isinstance(scope, str) or not scope.strip()):
            raise ValueError('Invalid event scope')
        with self._lock:
            if self._current is not None and self._current.scope == scope:
                return self._current
            self._members.clear()
            self._current = None
            if scope is not None:
                code = ''.join(secrets.choice(ALPHABET) for _ in range(CODE_LENGTH))
                while code == self._previous_code:
                    code = ''.join(secrets.choice(ALPHABET) for _ in range(CODE_LENGTH))
                self._previous_code = code
                self._current = Admission(scope, secrets.token_urlsafe(24), code)
            return self._current

    def current(self):
        with self._lock:
            return self._current

    def verify_code(self, supplied):
        """Return the admission epoch or None; never return the code.

        Rate limiting belongs at the HTTP admission boundary; this primitive
        does not implement request throttling or physical-presence verification.
        """
        with self._lock:
            if self._current is None:
                return None
            normalized = supplied.strip().upper() if isinstance(supplied, str) and len(supplied) <= 32 else ''
            valid = (len(normalized) == CODE_LENGTH and normalized.isascii()
                     and hmac.compare_digest(normalized, self._current.code))
            return self._current.epoch if valid else None

    def admit(self, epoch, server_session_id, team_id):
        """Bind a verified epoch to a server-authenticated engine team."""
        with self._lock:
            if (self._current is None or epoch != self._current.epoch or
                    not isinstance(server_session_id, str) or not server_session_id or
                    not isinstance(team_id, str) or not team_id):
                return False
            self._members.add((server_session_id, team_id))
            return True

    def allows(self, server_session_id, team_id):
        with self._lock:
            return (self._current is not None and isinstance(server_session_id, str)
                    and isinstance(team_id, str) and (server_session_id, team_id) in self._members)
