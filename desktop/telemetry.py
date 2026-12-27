"""Convert the timer's timestamped GPS and IMU streams into lap traces."""

import bisect
import io
import math
import statistics
from itertools import pairwise


GPS_GAP_MS = 850
UINT32_MASK = (1 << 32) - 1


def recording_header(raw):
    end = raw.find(b"\n", 0, 100)
    if end == -1:
        raise ValueError("Glava datoteke telemetrije je nepopolna.")
    values = raw[:end].split(b",")
    if len(values) != 4 or values[:2] != [b"LAPTIMER", b"1"]:
        raise ValueError("Različica datoteke telemetrije ni podprta.")
    return int(values[2]), int(values[3])


def parse(raw, session_id):
    identifier, origin = recording_header(raw)
    if identifier != session_id:
        raise ValueError("Telemetrija ne pripada tej vožnji ali ima neznano različico.")
    gps, imu, laps = [], [], {}
    dropped = None
    broken = 0
    stream = io.BytesIO(raw)
    next(stream)
    for row in stream:
        if row.startswith(b"SESSION,"):
            continue
        fields = row.split(b",")
        kind = fields[0]
        try:
            if kind == b"GPS" and len(fields) == 7:
                at = (int(fields[1]) - origin) & UINT32_MASK
                lat, lon, speed = map(float, fields[3:6])
                if not (-90 <= lat <= 90 and -180 <= lon <= 180 and 0 <= speed <= 450):
                    raise ValueError
                gps.append((at, lat, lon, speed))
            elif kind == b"IMU" and len(fields) == 14:
                at = (int(fields[1]) - origin) & UINT32_MASK
                us = int(fields[2])
                lean, accel, yaw = map(float, (fields[4], fields[6], fields[7]))
                if fields[3] == b"1" and math.isfinite(lean) and math.isfinite(accel):
                    imu.append((at, us, lean, accel, yaw if math.isfinite(yaw) else None))
                else:
                    imu.append((at, us, None, None, None))
            elif kind == b"LAP" and len(fields) in (4, 8):
                start = (int(fields[1]) - origin) & UINT32_MASK
                stop = (int(fields[2]) - origin) & UINT32_MASK
                laps[int(fields[3])] = (start, stop)
            elif kind == b"END" and len(fields) == 2:
                dropped = int(fields[1])
            else:
                raise ValueError
        except (ValueError, OverflowError):
            broken += 1
    gps.sort()
    imu.sort(key=lambda row: row[0])
    return gps, imu, laps, dropped, broken


def mean_channels(imu, timestamps, at, window):
    lo = bisect.bisect_left(timestamps, at - window)
    hi = bisect.bisect_right(timestamps, at + window)
    valid = [row for row in imu[lo:hi] if row[2] is not None]
    if not valid:
        return None, None, None
    yaw = [row[4] for row in valid if row[4] is not None]
    return (statistics.fmean(row[2] for row in valid), statistics.fmean(row[3] for row in valid),
            statistics.fmean(yaw) if yaw else None)


def fused_point(a, b, fraction, imu, timestamps):
    at = a[0] + (b[0] - a[0]) * fraction
    x, y, speed = (a[i] + (b[i] - a[i]) * fraction for i in (1, 2, 3))
    lean, accel, yaw = mean_channels(imu, timestamps, at, 55)
    dx, dy = b[1] - a[1], b[2] - a[2]
    chord = math.hypot(dx, dy)
    velocity = speed / 3.6
    if yaw is not None and chord > 1 and velocity > 4 and 0 < fraction < 1:
        rate = math.radians(yaw)
        # A coordinated turn gives |yaw rate| ≈ g*tan(|lean|)/speed.
        # Gyro supplies the sign, GNSS supplies both position anchors.
        if abs(lean) < 70 and abs(rate) > .04:
            lean_rate = 9.80665 * abs(math.tan(math.radians(lean))) / velocity
            rate = .8 * rate + .2 * math.copysign(min(lean_rate, 2), rate)
        interval = (b[0] - a[0]) / 1000
        offset = -.5 * velocity * rate * interval**2 * fraction * (1 - fraction)
        offset = max(-.7, min(.7, offset))
        x -= dy / chord * offset
        y += dx / chord * offset
    return at, x, y, speed, lean, accel


def lap_path(gps, gps_times, imu, imu_times, bounds, duration):
    start, stop = bounds
    if stop <= start or abs(stop - start - duration) > 1600:
        return []
    lo = max(0, bisect.bisect_left(gps_times, start) - 1)
    hi = bisect.bisect_right(gps_times, stop) + 1
    groups, points = [], []
    for a, b in pairwise(gps[lo:hi]):
        dt = b[0] - a[0]
        if not 0 < dt <= GPS_GAP_MS or math.hypot(b[1] - a[1], b[2] - a[2]) > 90 * dt / 1000 + 5:
            if len(points) > 1:
                groups.append(points)
            points = []
            continue
        left, right = max(start, a[0]), min(stop, b[0])
        if left > right:
            continue
        fractions = [(left - a[0]) / dt, (right - a[0]) / dt]
        fractions.extend((at - a[0]) / dt for at in range(a[0] + 50, right, 50) if at > left)
        for fraction in sorted(set(fractions)):
            at, x, y, speed, lean, accel = fused_point(a, b, fraction, imu, imu_times)
            elapsed = round((at - start) * duration / (stop - start))
            if points and elapsed == points[-1][0]:
                continue
            points.append([elapsed, round(x, 3), round(y, 3), round(speed, 2),
                           round(lean, 2) if lean is not None else None,
                           round(accel, 3) if accel is not None else None])
    if len(points) > 1:
        groups.append(points)
    return groups


def analyze(ride, raw):
    result = dict(ride, traces={}, imuHz=None, rawImuCount=0, gpsCount=0, warnings=[])
    if not raw:
        result["warnings"].append("Ta vožnja vsebuje samo čase in sektorje.")
        return result
    gps, imu, windows, dropped, broken = parse(raw, ride["session"]["id"])
    if any(lap["sectorsMs"] is None for lap in ride["laps"]):
        result["warnings"].append("Starejši CSV vsebuje ocenjene čase iz oznak GPS. Uradni sektorji so v arhivu timerja.")
    result.update(rawImuCount=len(imu), gpsCount=len(gps))
    deltas = [(b[1] - a[1]) & UINT32_MASK for a, b in pairwise(imu)]
    intervals = [step for step in deltas if 1000 <= step <= 100_000]
    if intervals:
        typical = statistics.median(intervals)
        result["imuHz"] = round(1_000_000 / typical, 1)
        if any(step > 3 * typical for step in deltas):
            result["warnings"].append("IMU ima časovne vrzeli. Graf uporablja razpoložljive vzorce.")
    if dropped is None:
        result["warnings"].append("Posnetek nima zaključnega zapisa. Analiza uporablja ohranjene vzorce.")
    elif dropped:
        result["warnings"].append(f"Med zapisovanjem je izpadlo {dropped} vrstic telemetrije.")
    if broken:
        result["warnings"].append(f"Preskočenih poškodovanih vrstic: {broken}.")
    if not gps:
        result["warnings"].append("Vožnja ne vsebuje uporabnih točk GPS.")
        return result
    _, lat0, lon0, _ = gps[0]
    lon_scale = 111320 * math.cos(math.radians(lat0))
    local = [(at, (lon - lon0) * lon_scale, (lat - lat0) * 111320, speed) for at, lat, lon, speed in gps]
    gps_times = [row[0] for row in local]
    imu_times = [row[0] for row in imu]
    for lap in ride["laps"]:
        number = lap["number"]
        if number in windows:
            result["traces"][number] = lap_path(local, gps_times, imu, imu_times, windows[number], lap["lapMs"])
    if not any(result["traces"].values()):
        result["warnings"].append("Časi so shranjeni, vendar noben krog nima uporabne GPS sledi.")
    if not any(row[2] is not None for row in imu):
        result["warnings"].append("Za nagib in vzdolžni pospešek je potrebna kalibracija IMU na timerju.")
    return result
