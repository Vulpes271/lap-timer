"""Import a timer recording directly from its SD card."""

import hashlib
import io
import json
import math
import re

from telemetry import UINT32_MASK, recording_header
from timer import validate_ride


OLD_FILENAME = re.compile(r"([0-9A-Fa-f]{1,8})-(\d{1,8})-(\d{1,10})-(\d{1,10})\.csv", re.IGNORECASE)


def _session(device, identifier, day=0, track="Vožnja s kartice SD", utc=0):
    return device, {"id": identifier, "day": day, "number": 1, "track": track, "startUtcMs": utc}


def _laps(raw):
    laps = {}
    for row in io.BytesIO(raw):
        if not row.startswith(b"LAP,"):
            continue
        fields = row.split(b",")
        try:
            if len(fields) not in (4, 8):
                continue
            start, end, number = map(int, fields[1:4])
            if not (1 <= number <= 512 and 0 <= start <= UINT32_MASK and 0 <= end <= UINT32_MASK):
                continue
            if len(fields) == 8:
                total, *sectors = map(int, fields[4:])
                if 0 < total <= 3_600_000 and min(sectors) > 0 and abs(sum(sectors) - total) <= 3:
                    laps[number] = {"number": number, "lapMs": total, "sectorsMs": sectors}
            else:
                total = (end - start) & UINT32_MASK
                if 0 < total <= 3_600_000:
                    laps.setdefault(number, {"number": number, "lapMs": total, "sectorsMs": None})
        except ValueError:
            continue
    return [laps[number] for number in sorted(laps)]


def _telemetry(raw, filename):
    identifier, _ = recording_header(raw)
    if not 0 < identifier <= UINT32_MASK:
        raise ValueError("CSV ima neveljaven ID vožnje.")
    start = raw.index(b"\n") + 1
    if raw.startswith(b"SESSION,", start):
        end = raw.find(b"\n", start, start + 2048)
        if end < 0:
            raise ValueError("CSV opis vožnje je nepopoln.")
        meta = json.loads(raw[start + len(b"SESSION,"):end])
        if not isinstance(meta, dict) or not isinstance(meta.get("device"), str) or not isinstance(meta.get("session"), dict):
            raise ValueError("V datoteki manjka opis naprave ali vožnje.")
        device, session = meta["device"], meta["session"]
    else:
        # Older telemetry named the device and session in the filename.
        match = OLD_FILENAME.fullmatch(filename)
        if match and int(match[4]) == identifier:
            device, session = _session(match[1].upper(), identifier, int(match[2]), utc=int(match[3]))
        else:
            digest = hashlib.sha256(raw).hexdigest()[:12].upper()
            device, session = _session("SD-" + digest, identifier)
    laps = _laps(raw)
    ride = {"session": dict(session, lapCount=len(laps)), "laps": laps}
    if not device or len(device) > 128:
        raise ValueError("V datoteki manjka veljavna oznaka naprave.")
    return device, validate_ride(ride, identifier, card=True), raw


def _diagnostic(raw):
    """Adapt older terminal-v1 logs that already contain completed timing events."""
    digest = hashlib.sha256(raw).digest()
    identifier = int.from_bytes(digest[:6], "big") or 1
    device = "SD-LOG-" + digest[6:12].hex().upper()
    rows = io.BytesIO(raw)
    header = rows.readline()
    if b"source=REAL" not in header:
        raise ValueError("Izberi posnetek vožnje iz mape telemetry ali pravi dnevnik iz mape sessions.")
    metadata = dict(part.split("=", 1) for part in rows.readline().decode().strip().removeprefix("# ").split(",") if "=" in part)
    output = io.BytesIO()
    output.write(f"LAPTIMER,1,{identifier},0\n".encode())
    zero, start, count = 0.0, None, 0
    for line in rows:
        fields = line.rstrip().split(b",")
        try:
            if fields[0] == b"GPS" and len(fields) == 13:
                if fields[4] == b"1" and 0 < float(fields[9]) <= 3 and int(fields[10]) >= 4:
                    output.write(b"GPS," + b",".join(fields[1:3] + fields[5:9]) + b"\n")
            elif fields[0] == b"IMU" and len(fields) == 14 and fields[3] == b"1":
                lean = math.remainder(float(fields[10]) - zero, 360)
                attitude = fields[12]
                imu = fields[1:3] + [attitude, str(lean).encode(), b"nan", fields[11], b"nan"] + fields[4:10]
                output.write(b"IMU," + b",".join(imu) + b"\n")
            elif fields[0] == b"EVENT" and len(fields) > 3:
                values = dict(part.split(b"=", 1) for part in fields[3:] if b"=" in part)
                if fields[2] == b"CALIBRATION":
                    zero = float(values.get(b"lean_zero", b"0"))
                if fields[2] != b"TIMING":
                    continue
                at, kind = int(fields[1]), int(values[b"kind"])
                if kind in (1, 4):
                    start = at
                elif kind == 5:
                    start = None
                elif kind == 2:
                    times = [round(float(values[name])) for name in (b"lap_ms", b"s1", b"s2", b"s3")]
                    if min(times) > 0 and count < 512 and abs(sum(times[1:]) - times[0]) <= 3:
                        count += 1
                        bounds = [start if start is not None else at, at, count]
                        output.write(("LAP," + ",".join(map(str, bounds + times)) + "\n").encode())
                    start = at
        except (ValueError, KeyError, OverflowError):
            continue
    if not count:
        raise ValueError("Starejši dnevnik ne vsebuje zaključenega kroga.")
    raw = output.getvalue()
    device, session = _session(device, identifier, int(metadata.get("day", 0)), metadata.get("track", "Vožnja s kartice SD"))
    laps = _laps(raw)
    ride = {"session": dict(session, lapCount=len(laps)), "laps": laps}
    return device, validate_ride(ride, identifier, card=True), raw


def read_recording(raw, filename):
    if raw.startswith(b"LAPTIMER,"):
        return _telemetry(raw, filename)
    if raw.startswith(b"# firmware=terminal-v1,"):
        return _diagnostic(raw)
    raise ValueError("Izberi CSV iz mape telemetry ali sessions na kartici timerja.")
