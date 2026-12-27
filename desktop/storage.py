"""Local database and Android backup interchange."""

import gzip
import json
import math
import sqlite3
import time
from contextlib import closing, contextmanager


APPLICATION_ID = 0x4C544450
TYRE_TEXT = ("brand", "model", "dimension", "size", "compound", "dot", "rawCode", "pieceLabel", "note")


def json_bytes(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()


def android_snapshot(raw):
    data = json.loads(raw)
    if not isinstance(data, dict) or type(data.get("exportVersion")) is not int or not 1 <= data["exportVersion"] <= 5:
        raise ValueError("Izberi Androidovo kopijo Track Day Log (JSON, različica 1–5).")
    tyres = data.get("tyres", [])
    if not isinstance(tyres, list) or not all(
        isinstance(tyre, dict) and type(tyre.get("id")) is int and tyre["id"] > 0 for tyre in tyres
    ) or len({tyre["id"] for tyre in tyres}) != len(tyres):
        raise ValueError("Kopija vsebuje neveljavne identitete gum.")
    if "motorcycles" not in data or not isinstance(data["motorcycles"], list):
        raise ValueError("V kopiji manjka seznam motorjev.")
    data.setdefault("tyres", [])
    json_bytes(data)
    return data


class Store:
    def __init__(self, path):
        self.path = path
        with self.connect() as db:
            db.executescript(f"""
                PRAGMA application_id = {APPLICATION_ID};
                PRAGMA user_version = 1;
                CREATE TABLE IF NOT EXISTS garage (
                    id INTEGER PRIMARY KEY CHECK(id=1), snapshot BLOB NOT NULL,
                    revision INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS rides (
                    device TEXT NOT NULL, session_id INTEGER NOT NULL, day INTEGER NOT NULL,
                    payload BLOB NOT NULL, telemetry BLOB,
                    PRIMARY KEY(device, session_id)
                );
            """)
            db.execute("INSERT OR IGNORE INTO garage VALUES(1,?,0)", (
                json_bytes({"exportVersion": 5, "motorcycles": [], "tyres": []}),))

    @contextmanager
    def connect(self):
        with closing(sqlite3.connect(self.path, timeout=15)) as db, db:
            yield db

    @staticmethod
    def _garage(db):
        snapshot, revision = db.execute("SELECT snapshot,revision FROM garage WHERE id=1").fetchone()
        return json.loads(snapshot), revision

    def garage(self):
        with self.connect() as db:
            data, revision = self._garage(db)
        return {"tyres": data["tyres"], "motors": data["motorcycles"], "revision": revision}

    @staticmethod
    def _save_garage(db, data):
        data["createdAt"] = time.time_ns() // 1_000_000
        db.execute("UPDATE garage SET snapshot=?,revision=revision+1 WHERE id=1", (json_bytes(data),))

    def export_android(self):
        with self.connect() as db:
            return db.execute("SELECT snapshot FROM garage WHERE id=1").fetchone()[0]

    def replace_android(self, raw):
        data = android_snapshot(raw)
        with self.connect() as db:
            self._save_garage(db, data)

    def save_tyre(self, fields):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            data, revision = self._garage(db)
            if fields.get("revision") != revision:
                raise ValueError("Zaloga se je medtem spremenila. Osveži seznam in ponovi vnos.")
            tyres = data["tyres"]
            tyre_id = fields.get("id")
            current = next((tyre for tyre in tyres if tyre["id"] == tyre_id), None)
            if tyre_id is not None and current is None:
                raise ValueError("Guma ne obstaja več.")
            now = time.time_ns() // 1_000_000
            tyre = dict(current or {
                "id": max((row["id"] for row in tyres), default=0) + 1,
                "motorcycleId": 0, "isActive": False, "createdAt": now,
                "mountedAtDate": now, "removedAtDate": None, "isNewAtMounting": True,
            })
            for key in TYRE_TEXT:
                tyre[key] = str(fields.get(key) or "").strip()[:1000 if key == "note" else 140]
            if not tyre["brand"]:
                raise ValueError("Vpiši znamko gume.")
            tyre["dot"] = tyre["dot"] or None
            for key in ("purchasePrice", "initialKm"):
                value = float(fields.get(key) or 0)
                if not math.isfinite(value) or not 0 <= value <= 1_000_000:
                    raise ValueError("Cena in začetni kilometri morajo biti nenegativna števila.")
                tyre[key] = value
            tyre["initialKmKnown"] = fields.get("initialKmKnown") is True
            # Preserve the mileage already assigned by the Android day ledger.
            tyre["currentKm"] = tyre["initialKm"] + (
                max(0, current.get("currentKm", 0) - current.get("initialKm", 0)) if current else 0
            )
            condition = fields.get("conditionPercent")
            tyre["conditionPercent"] = 100 if condition in ("", None) else int(condition)
            if not 0 <= tyre["conditionPercent"] <= 100:
                raise ValueError("Stanje gume je med 0 in 100 %.")
            mounted = current and current.get("status", "MOUNTED") == "MOUNTED"
            if mounted:
                tyre["position"] = current.get("position", "REAR")
                tyre["status"] = "MOUNTED"
            else:
                tyre["status"], tyre["position"] = fields.get("status"), fields.get("position")
                if tyre["status"] not in ("STORED", "USED_UP") or tyre["position"] not in ("FRONT", "REAR"):
                    raise ValueError("Izberi položaj in stanje gume.")
            if current:
                tyres[tyres.index(current)] = tyre
            else:
                tyres.append(tyre)
            self._save_garage(db, data)
        return tyre

    def store_ride(self, device, ride, telemetry=None):
        info = ride["session"]
        compressed = gzip.compress(telemetry, compresslevel=3) if telemetry else None
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            previous = db.execute("SELECT payload FROM rides WHERE device=? AND session_id=?",
                                  (device, info["id"])).fetchone()
            if previous:
                old_ride = json.loads(previous[0])
                laps = {lap["number"]: lap for lap in old_ride["laps"]}
                for lap in ride["laps"]:
                    if lap["number"] not in laps or lap["sectorsMs"] is not None:
                        laps[lap["number"]] = lap
                if info.get("track") == "Vožnja s kartice SD":
                    info = old_ride["session"]
                info = dict(info, lapCount=len(laps))
                ride = dict(ride, session=info, laps=[laps[number] for number in sorted(laps)])
            db.execute("""
                INSERT INTO rides VALUES(?,?,?,?,?)
                ON CONFLICT(device,session_id) DO UPDATE SET day=excluded.day,payload=excluded.payload,
                    telemetry=COALESCE(excluded.telemetry,rides.telemetry)
            """, (device, info["id"], info["day"], json_bytes(ride), compressed))

    def rides(self):
        with self.connect() as db:
            rows = db.execute("""
                SELECT device,payload,telemetry IS NOT NULL FROM rides
                ORDER BY day DESC, session_id DESC
            """).fetchall()
        return [dict(json.loads(payload)["session"], device=device, telemetry=bool(available))
                for device, payload, available in rows]

    def ride(self, device, session_id):
        with self.connect() as db:
            row = db.execute("SELECT payload,telemetry FROM rides WHERE device=? AND session_id=?",
                             (device, session_id)).fetchone()
        if row is None:
            raise ValueError("Vožnja ne obstaja.")
        return json.loads(row[0]), gzip.decompress(row[1]) if row[1] else None

    def backup(self, destination):
        with self.connect() as source, closing(sqlite3.connect(destination)) as target:
            source.backup(target)

    def restore(self, source_path, previous_path):
        uri = source_path.resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as source:
            source.execute("PRAGMA trusted_schema=OFF")
            if (source.execute("PRAGMA application_id").fetchone()[0] != APPLICATION_ID
                    or source.execute("PRAGMA user_version").fetchone()[0] != 1
                    or source.execute("PRAGMA quick_check").fetchone() != ("ok",)):
                raise ValueError("Datoteka ni veljavna namizna kopija Lap Timerja.")
            data, _ = self._garage(source)
            android_snapshot(json_bytes(data))
            source.execute("SELECT device,session_id,day,payload,telemetry FROM rides LIMIT 0")
            self.backup(previous_path)
            with self.connect() as target:
                source.backup(target)
