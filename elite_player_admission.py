"""Step 47E: HTTP player admission. Call while holding controller lock.
Game-code verification is not proof of physical presence. A scheduled lead-in
is explicitly bundled with its own Blitz; all other game scopes are independent.
"""
from collections import deque
import time
from elite_player_access import ALPHABET, CODE_LENGTH

PLAYER_ACTIONS = frozenset(('/api/join','/api/team-name','/api/still-playing',
    '/api/wager','/api/answer','/api/final','/api/mini-answer','/api/skee-control'))

class AdmissionDenied(ValueError):
    def __init__(self, message='Enter the current game code shown on the TV.', status=403):
        super().__init__(message)
        self.status = status

class FailedCodeLimiter:
    """Bounded failure-only window. Do not trust proxy or client IP headers.
    A client bucket is supplemental; the global cap limits ID rotation.
    Global saturation can temporarily block new code entry, not admitted play.
    """
    def __init__(self, clock=time.monotonic, window=60, global_limit=120, client_limit=12):
        self.clock, self.window = clock, window
        self.global_limit, self.client_limit = global_limit, client_limit
        self.failures = deque()

    def check(self, key):
        now = self.clock()
        while self.failures and now-self.failures[0][0]>=self.window:
            self.failures.popleft()
        if len(self.failures)>=self.global_limit or sum(k==key for _,k in self.failures)>=self.client_limit:
            raise AdmissionDenied('Too many game code attempts. Try again shortly.',429)

    def fail(self,key):
        self.check(key)
        self.failures.append((self.clock(),key))

class PlayerAdmissionGate:
    def __init__(self, lifecycle):
        self.access = lifecycle
        self.limiter = FailedCodeLimiter()

    def paired(self):
        b,m=self.access.blitz.current(),self.access.mini.current()
        return bool(b and m and m.scope == 'mini|lead-in|' + b.scope.removeprefix('blitz|'))

    def allows(self, kind, session, team_id):
        slot=getattr(self.access,kind)
        if slot.allows(session,team_id): return True
        # Only a deliberately paired warm-up shares Blitz membership.
        return kind=='mini' and self.paired() and self.access.blitz.allows(session,team_id)

    def status(self, session, team_id, mini_active):
        if mini_active:
            if self.allows('mini',session,team_id): return 'admitted'
            if self.allows('blitz',session,team_id): return 'waiting'
            return 'code_required'
        if self.allows('blitz',session,team_id) or self.allows('mini',session,team_id): return 'admitted'
        return 'code_required'

    def _identity(self,engine,payload):
        values=[payload.get(k) for k in ('team_id','device_token','server_session_id')]
        if not all(isinstance(v,str) and 0<len(v)<=120 for v in values): return None
        return engine._authorized_team_locked(*values)

    def join(self,engine,payload):
        # Caller owns controller + engine locks. Never recover a team from a
        # client ID/name alone (both can be known by another phone).
        name,client=payload.get('team_name',''),payload.get('client_id','')
        if not isinstance(name,str) or not isinstance(client,str) or not client.strip() or len(client)>120:
            raise AdmissionDenied('Invalid team registration.',400)
        name=' '.join(name.strip().split()); client=client.strip()
        if not name or len(name)>40: raise AdmissionDenied('Enter a team name of 1–40 characters.',400)
        existing=next((t for t in engine.teams.values() if t.get('client_id')==client),None)
        verified=self._identity(engine,payload)
        if existing is not None and (verified is None or verified['id']!=existing['id']):
            raise AdmissionDenied('Existing team requires its original phone credential. Choose a new team name on a new phone.')
        if existing is not None and existing['name'].casefold()!=name.casefold():
            raise AdmissionDenied('Use Change Team Name for an existing team.',400)
        supplied=payload.get('access_code')
        hint=payload.get('access_game')
        session=engine.server_session_id
        if supplied in (None,'') and existing is not None:
            if (hint in (None,'') and any(self.allows(k,session,existing['id']) for k in ('blitz','mini'))):
                return engine.join_team(name,client_id=client)
        self.limiter.check(client)
        kinds=('blitz','mini') if hint in (None,'') else (hint,) if hint in ('blitz','mini') else ()
        matches=[]
        for kind in kinds:
            epoch=getattr(self.access,kind).verify_code(supplied)
            if epoch: matches.append((kind,epoch))
        if len(matches)!=1:
            self.limiter.fail(client)
            raise AdmissionDenied()
        kind,epoch=matches[0]
        team=engine.join_team(name,client_id=client)
        if not getattr(self.access,kind).admit(epoch,session,team['id']):
            raise AdmissionDenied('Game ended. Scan the current TV QR code.')
        if kind=='mini' and self.paired():
            b=self.access.blitz.current()
            self.access.blitz.admit(b.epoch,session,team['id'])
        return team

    def require(self,engine,payload,path,mini_active):
        team=self._identity(engine,payload)
        if team is None: raise AdmissionDenied('This phone is not attached to that team. Rejoin first.')
        session=engine.server_session_id; team_id=team['id']
        if path in ('/api/mini-answer','/api/skee-control'):
            allowed=mini_active and self.allows('mini',session,team_id)
        elif path in ('/api/wager','/api/answer','/api/final'):
            allowed=not mini_active and self.allows('blitz',session,team_id)
        else:
            allowed=self.status(session,team_id,mini_active) in ('admitted','waiting')
        if not allowed: raise AdmissionDenied()
        return team
