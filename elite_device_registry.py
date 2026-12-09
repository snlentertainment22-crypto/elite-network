import hashlib
import secrets
import sqlite3
import time
import re
from pathlib import Path
from contextlib import closing


class EliteDeviceRegistry:

    def __init__(self, db_path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)

        with closing(self._connect()) as db, db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS devices (
                    asset_id TEXT PRIMARY KEY,
                    model TEXT NOT NULL,
                    serial_number TEXT DEFAULT '',
                    venue_name TEXT DEFAULT 'Unassigned',
                    location TEXT DEFAULT '',
                    timezone TEXT DEFAULT 'America/Chicago',
                    credential_hash TEXT NOT NULL UNIQUE,
                    authorized INTEGER DEFAULT 1,
                    created_at REAL NOT NULL,
                    last_seen REAL
                )
            """)

            db.execute("BEGIN IMMEDIATE")
            columns = {r["name"] for r in db.execute("PRAGMA table_info(devices)")}
            if "last_heartbeat" not in columns:
                db.execute("ALTER TABLE devices ADD COLUMN last_heartbeat REAL")
                # Before Step 57A, last_seen was updated only by heartbeats.
                db.execute("UPDATE devices SET last_heartbeat=last_seen")
            if "last_tv_state" not in columns:
                db.execute("ALTER TABLE devices ADD COLUMN last_tv_state REAL")
            db.execute("""CREATE TABLE IF NOT EXISTS venues (
                venue_id TEXT PRIMARY KEY, name_key TEXT NOT NULL UNIQUE,
                venue_name TEXT NOT NULL, created_at REAL NOT NULL
            )""")
            if "venue_id" not in {r["name"] for r in db.execute("PRAGMA table_info(devices)")}:
                db.execute("ALTER TABLE devices ADD COLUMN venue_id TEXT REFERENCES venues(venue_id)")
            for row in db.execute("SELECT asset_id, venue_name FROM devices WHERE venue_id IS NULL").fetchall():
                venue_id, name = self._resolve_venue(db, row["venue_name"] or "Unassigned", legacy=True)
                db.execute("UPDATE devices SET venue_id=?, venue_name=? WHERE asset_id=?", (venue_id, name, row["asset_id"]))

    @staticmethod
    def _venue_name(name):
        if not isinstance(name, str) or len(name) > 120 or any(ord(c) < 32 for c in name):
            raise ValueError("Invalid venue name")
        name = name.strip()
        if not name:
            raise ValueError("Venue name required")
        return name, name.casefold()

    def _resolve_venue(self, db, name, legacy=False):
        name, key = self._venue_name(name)
        if key == "unassigned":
            return None, "Unassigned"
        if not legacy and re.fullmatch(r"EV-[0-9]{3,}", name.upper()):
            row = db.execute("SELECT venue_id, venue_name FROM venues WHERE venue_id=?", (name.upper(),)).fetchone()
            if not row:
                raise ValueError("Unknown venue ID")
            return row["venue_id"], row["venue_name"]
        row = db.execute("SELECT venue_id, venue_name FROM venues WHERE name_key=?", (key,)).fetchone()
        if row:
            return row["venue_id"], row["venue_name"]
        number = db.execute("SELECT COALESCE(MAX(CAST(substr(venue_id,4) AS INTEGER)),0)+1 FROM venues").fetchone()[0]
        venue_id = f"EV-{number:03d}"
        db.execute("INSERT INTO venues VALUES (?,?,?,?)", (venue_id, key, name, time.time()))
        return venue_id, name

    def list_venues(self):
        with closing(self._connect()) as db:
            return [dict(row) for row in db.execute("SELECT venue_id, venue_name FROM venues ORDER BY CAST(substr(venue_id,4) AS INTEGER)")]

    def rename_venue(self, venue_id, name):
        name, key = self._venue_name(name)
        if not isinstance(venue_id, str) or not re.fullmatch(r"EV-[0-9]{3,}", venue_id) or key == "unassigned" or re.fullmatch(r"EV-[0-9]{3,}", name.upper()):
            raise ValueError("Invalid venue rename")
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM venues WHERE venue_id=?", (venue_id,)).fetchone():
                return False
            if db.execute("SELECT 1 FROM venues WHERE name_key=? AND venue_id<>?", (key, venue_id)).fetchone():
                raise ValueError("Venue name already exists")
            result = db.execute("UPDATE venues SET name_key=?, venue_name=? WHERE venue_id=?", (key, name, venue_id))
            if not result.rowcount:
                return False
            db.execute("UPDATE devices SET venue_name=? WHERE venue_id=?", (name, venue_id))
            return True

    # ELITE_ONE_TIME_ACTIVATION

    def _ensure_activation_table(self, db):
        db.execute("""
            CREATE TABLE IF NOT EXISTS pending_activations (
                code TEXT PRIMARY KEY,
                credential_hash TEXT NOT NULL UNIQUE,
                expires_at REAL NOT NULL
            )
        """)

    def browser_activation_status(self, credential):
        if not credential:
            return {"state": "missing"}
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            self._ensure_activation_table(db)
            digest = self._hash(credential)
            device = db.execute("""
                SELECT asset_id, authorized FROM devices
                WHERE credential_hash = ?
            """, (digest,)).fetchone()
            if device:
                return {"state": "authorized" if device["authorized"] else "revoked",
                        "asset_id": device["asset_id"]}
            pending = db.execute("""
                SELECT code, expires_at FROM pending_activations
                WHERE credential_hash = ? AND expires_at > ?
            """, (digest, time.time())).fetchone()
            if pending:
                return {"state": "pending", "activation_code": pending["code"],
                        "expires_in": max(0, int(pending["expires_at"] - time.time()))}
            return {"state": "expired"}

    def request_activation(self):
        now = time.time()
        credential = secrets.token_urlsafe(32)

        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            self._ensure_activation_table(db)

            db.execute(
                "DELETE FROM pending_activations WHERE expires_at <= ?",
                (now,)
            )

            count = db.execute(
                "SELECT COUNT(*) FROM pending_activations"
            ).fetchone()[0]

            if count >= 100:
                raise ValueError("Activation queue full. Try again later.")

            while True:
                code = secrets.token_hex(5).upper()
                exists = db.execute(
                    "SELECT 1 FROM pending_activations WHERE code = ?",
                    (code,)
                ).fetchone()
                if not exists:
                    break

            db.execute("""
                INSERT INTO pending_activations
                (code, credential_hash, expires_at)
                VALUES (?, ?, ?)
            """, (code, self._hash(credential), now + 600))

        return {
            "activation_code": code,
            "device_credential": credential,
            "expires_in": 600
        }

    def approve_activation(
        self, code, asset_id, model,
        venue_name="Unassigned", location=""
    ):
        code = code.strip().upper()
        asset_id = asset_id.strip().upper()

        if not re.fullmatch(r"EN-[0-9]{3,}", asset_id):
            raise ValueError("Invalid Elite Box asset ID")

        if not re.fullmatch(r"[A-F0-9]{10}", code):
            raise ValueError("Invalid activation code")

        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            self._ensure_activation_table(db)

            row = db.execute("""
                SELECT credential_hash
                FROM pending_activations
                WHERE code = ? AND expires_at > ?
            """, (code, time.time())).fetchone()

            if not row:
                raise ValueError("Invalid or expired activation code")

            existing = db.execute(
                "SELECT 1 FROM devices WHERE asset_id = ?",
                (asset_id,)
            ).fetchone()

            if existing:
                raise ValueError("Asset ID already registered")

            venue_id, venue_name = self._resolve_venue(db, venue_name)
            db.execute("""
                INSERT INTO devices (
                    asset_id, model, venue_name, venue_id,
                    location, credential_hash, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """, (
                asset_id, model, venue_name, venue_id, location,
                row["credential_hash"], time.time()
            ))

            db.execute(
                "DELETE FROM pending_activations WHERE code = ?",
                (code,)
            )

        return {"asset_id": asset_id, "authorized": True}

    def reactivate(self, asset_id, code):
        if not isinstance(asset_id, str) or not re.fullmatch(r"EN-[0-9]{3,}", asset_id):
            raise ValueError("Invalid asset ID")
        if not isinstance(code, str) or not re.fullmatch(r"[A-F0-9]{10}", code):
            raise ValueError("Invalid activation code")
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            self._ensure_activation_table(db)
            pending = db.execute("SELECT credential_hash FROM pending_activations WHERE code=? AND expires_at>?", (code, time.time())).fetchone()
            if not pending:
                raise ValueError("Invalid or expired activation code")
            result = db.execute("UPDATE devices SET credential_hash=?, authorized=1, last_seen=NULL, last_heartbeat=NULL, last_tv_state=NULL WHERE asset_id=? AND authorized=0", (pending["credential_hash"], asset_id))
            if result.rowcount != 1:
                raise ValueError("Device must exist and be revoked")
            db.execute("DELETE FROM pending_activations WHERE code=?", (code,))
        return True

    def _connect(self):
        db = sqlite3.connect(self.db_path, timeout=10)
        db.row_factory = sqlite3.Row
        return db

    @staticmethod
    def _hash(credential):
        return hashlib.sha256(
            credential.encode("utf-8")
        ).hexdigest()

    def provision(self, asset_id, model, serial_number=""):
        asset_id = asset_id.strip().upper()

        if not re.fullmatch(r"EN-\d{3,}", asset_id):
            raise ValueError("Invalid Elite Box asset ID")

        credential = secrets.token_urlsafe(32)

        with closing(self._connect()) as db, db:
            db.execute("""
                INSERT INTO devices (
                    asset_id, model, serial_number,
                    credential_hash, created_at
                ) VALUES (?, ?, ?, ?, ?)
            """, (
                asset_id, model, serial_number,
                self._hash(credential), time.time()
            ))

        return credential

    def authenticate(self, credential, include_activity=False):
        if not isinstance(credential, str) or not credential:
            return None

        with closing(self._connect()) as db:
            fields = "asset_id, venue_id, venue_name, location, timezone"
            if include_activity:
                fields += ", last_tv_state"
            row = db.execute(
                "SELECT " + fields + " FROM devices WHERE credential_hash=? AND authorized=1",
                (self._hash(credential),)
            ).fetchone()

            return dict(row) if row else None

    def heartbeat(self, credential):
        if not isinstance(credential, str) or not credential:
            return False

        with closing(self._connect()) as db, db:
            now = time.time()
            result = db.execute("""
                UPDATE devices
                SET last_seen = ?, last_heartbeat = ?
                WHERE credential_hash = ?
                AND authorized = 1
            """, (now, now, self._hash(credential)))

            return result.rowcount == 1

    def note_tv_state(self, credential):
        """Record a successfully served authenticated TV snapshot, at most every 15s.

        Recheck the credential and authorization in the UPDATE so a revoked or
        replaced credential cannot update another device's connectivity.
        """
        if not isinstance(credential, str) or not credential:
            return False
        with closing(self._connect()) as db, db:
            now = time.time()
            result = db.execute("""
                UPDATE devices SET last_tv_state=?, last_seen=?
                WHERE credential_hash=? AND authorized=1
                AND (last_tv_state IS NULL OR last_tv_state<=? OR last_tv_state>?)
            """, (now, now, self._hash(credential), now-15, now))
            return result.rowcount == 1

    def assign(self, asset_id, venue_name, location=""):
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM devices WHERE asset_id=?", (asset_id,)).fetchone():
                return False
            venue_id, venue_name = self._resolve_venue(db, venue_name)
            result = db.execute("""
                UPDATE devices
                SET venue_id = ?, venue_name = ?, location = ?
                WHERE asset_id = ?
            """, (venue_id, venue_name, location, asset_id))

            return result.rowcount == 1

    def revoke(self, asset_id):
        with closing(self._connect()) as db, db:
            result = db.execute("""
                UPDATE devices
                SET authorized = 0
                WHERE asset_id = ?
            """, (asset_id,))

            return result.rowcount == 1

    def list_devices(self):
        with closing(self._connect()) as db:
            rows = db.execute("""
                SELECT asset_id, model, serial_number,
                       venue_id, venue_name, location, timezone,
                       authorized, created_at, last_seen, last_heartbeat, last_tv_state
                FROM devices
                ORDER BY asset_id
            """).fetchall()

        now = time.time()
        devices = []

        for row in rows:
            device = dict(row)
            device["authorized"] = bool(device["authorized"])
            device["online"] = bool(
                device["authorized"]
                and device["last_seen"] is not None
                and 0 <= now - device["last_seen"] <= 45
            )
            devices.append(device)

        return devices
