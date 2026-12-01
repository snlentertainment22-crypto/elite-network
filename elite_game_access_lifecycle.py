"""Step 47B: server-private access lifecycles; no enforcement or HTTP changes.

All controller calls must be under NetworkController.lock. Never take scope
identifiers from HTTP clients. The two slots are independent because a Blitz
registration window can overlap a mini-game. Team authorization is a later step.
"""
from elite_player_access import PlayerAccess

SHOW_KINDS = {"sports_blitz", "elite_blitz", "after_dark"}


def standalone_scope(start_iso):
    return "mini|scheduled|" + start_iso if isinstance(start_iso, str) and start_iso else None


class GameAccessLifecycle:
    def __init__(self):
        self.blitz = PlayerAccess()
        self.mini = PlayerAccess()

    def close(self):
        self.blitz.select(None)
        self.mini.select(None)

    def sync(self, base, active_event_instance, active_mini_scope, completed=(), *, mini_min_gap=180):
        """Observe authoritative scheduler/controller state, never public input."""
        blitz = None
        mini = None
        if active_event_instance:
            blitz = "blitz|" + active_event_instance
        elif base.get("lead_in_phase") in ("join", "mini_game", "teams_ready"):
            event = base.get("lead_in_next_event") or {}
            if event.get("kind") in SHOW_KINDS and event.get("id") and event.get("start_iso"):
                instance = f"{event['id']}|{event['start_iso']}"
                if instance not in completed:
                    blitz = "blitz|" + instance
        if not active_event_instance:
            if active_mini_scope:
                mini = active_mini_scope
            elif not blitz and base.get("network_on_air") and (base.get("program") or {}).get("kind", "channel") == "channel":
                upcoming = base.get("standalone_mini_signup") or {}
                seconds = upcoming.get("seconds_until")
                next_show = (base.get("next_event") or {}).get("seconds_until")
                if (type(seconds) is int and 0 <= seconds <= 300
                        and (next_show is None or next_show - seconds >= mini_min_gap)):
                    mini = standalone_scope(upcoming.get("start_iso"))
        self.blitz.select(blitz)
        self.mini.select(mini)
