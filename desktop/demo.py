"""Reproducible, synthetic ten-lap run for trying the analysis offline."""

import io
import math


TIMES = (
    (22400, 20200, 24350), (21800, 20120, 23700), (21620, 19850, 23480),
    (21580, 19640, 23400), (21180, 19970, 23570), (21560, 19720, 23100),
    (21290, 19680, 23210), (21130, 19750, 23170), (21360, 19430, 23100),
    (21440, 19600, 22950),
)
GATES = (0, .35, .67, 1)
OUTLINE = (
    (72, 0), (182, 0), (260, 18), (278, 75), (234, 103), (186, 84),
    (146, 104), (168, 170), (132, 227), (50, 214), (16, 177),
    (50, 132), (101, 122), (100, 91), (18, 83), (-26, 42), (10, 4),
)
DEMO_DEVICE = "DEMO-PC"


def _curve(points, progress, lap):
    offset = progress * len(points)
    index = math.floor(offset)
    t = offset - index
    a, b, c, d = (points[i % len(points)] for i in range(index - 1, index + 3))
    line_offset = (lap - 5) * .65 * math.sin(progress * math.tau * 3)
    return tuple(
        .5 * ((2 * y) + (-x + z) * t + (2*x - 5*y + 4*z - w) * t*t + (-x + 3*y - 3*z + w) * t*t*t)
        + line_offset
        for x, y, z, w in zip(a, b, c, d)
    )


def demo_ride():
    laps = [dict(number=i, lapMs=sum(times), sectorsMs=list(times)) for i, times in enumerate(TIMES, 1)]
    ride = {"session": {"id": 1, "day": 0, "number": 1, "track": "Demo · testna steza", "lapCount": len(laps)},
            "laps": laps}
    out = io.StringIO()
    out.write("LAPTIMER,1,1,0\n")
    start = 0
    for lap in laps:
        number, duration = lap["number"], lap["lapMs"]
        end = start + duration
        out.write(f"LAP,{start},{end},{number}\n")
        for at in range((start + 4) // 5 * 5, end, 5):
            elapsed = at - start
            phase = elapsed / duration
            lean = 43 * math.sin(math.tau * (3 * phase + .11)) * math.sin(math.pi * phase) + number * .25
            accel = .44 * math.sin(math.tau * (4 * phase - .12 + number * .002))
            yaw = 45 * math.sin(math.tau * (3 * phase + .09))
            out.write(f"IMU,{at},{at*1000},1,{lean:.3f},0,{accel:.4f},{yaw:.3f},{accel:.4f},0,1,0,0,{yaw:.3f}\n")
            if at % 200 == 0:
                used = 0
                for i, sector in enumerate(lap["sectorsMs"]):
                    if elapsed < used + sector:
                        progress = GATES[i] + (GATES[i+1] - GATES[i]) * (elapsed - used) / sector
                        break
                    used += sector
                x, y = _curve(OUTLINE, progress, number)
                speed = 103 + 29 * math.cos(math.tau * (phase * 4 + .05)) + number * .35
                out.write(f"GPS,{at},{at},{44.8+y/111320:.8f},{12.1+x/79000:.8f},{speed:.3f},nan\n")
        start = end
    x, y = OUTLINE[0]
    out.write(f"GPS,{start},{start},{44.8+y/111320:.8f},{12.1+x/79000:.8f},104,nan\nEND,0\n")
    return ride, out.getvalue().encode()
