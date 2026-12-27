export const colors = ["#6acbff", "#f7bf72", "#bcabf8", "#f491a4", "#70dfdd",
  "#dee78e", "#8ba6fa", "#f1a8dd", "#f2dbab", "#a9b5c3"];
export const colorFor = number => colors[(number - 1) % colors.length];
export const green = "#70ebad";
const red = "#ffa08c";
const muted = "#9aacb7";
const grid = "#26343d";

export function formatTime(ms) {
  if (!Number.isFinite(ms)) return "–";
  const rounded = Math.round(ms);
  return `${Math.floor(rounded / 60000)}:${(rounded % 60000 / 1000).toFixed(3).padStart(6, "0")}`;
}

export function prepareTrace(groups) {
  let distance = 0;
  for (const group of groups) {
    let previous;
    for (const point of group) {
      if (previous) distance += Math.hypot(point[1] - previous[1], point[2] - previous[2]);
      point[6] = distance;
      previous = point;
    }
  }
  return {groups, distance};
}

function interpolate(a, b, fraction) {
  return a.map((value, i) => value === null || b[i] === null ? null : value + (b[i] - value) * fraction);
}

function at(trace, key, value) {
  for (const group of trace.groups) {
    if (value < group[0][key] || value > group.at(-1)[key]) continue;
    let lo = 0;
    let hi = group.length - 1;
    while (lo + 1 < hi) {
      const mid = Math.floor((lo + hi) / 2);
      if (group[mid][key] <= value) lo = mid;
      else hi = mid;
    }
    const span = group[hi][key] - group[lo][key];
    return span > 0 ? interpolate(group[lo], group[hi], (value - group[lo][key]) / span) : group[lo];
  }
  return null;
}

function complete(reference, lap) {
  return !!reference?.distance && reference.groups.length === 1 &&
    reference.groups[0][0][0] === 0 && reference.groups[0].at(-1)[0] === lap.lapMs;
}

function official(laps) {
  return [0, 1, 2].map(index => {
    let best;
    for (const lap of laps) {
      if (!lap.sectorsMs) continue;
      const duration = lap.sectorsMs[index];
      if (best && best.duration <= duration) continue;
      const start = lap.sectorsMs.slice(0, index).reduce((sum, value) => sum + value, 0);
      best = {number: lap.number, start, end: index === 2 ? lap.lapMs : start + duration, duration};
    }
    return best;
  }).filter(Boolean);
}

function crossingTimes(trace, lap, gates) {
  let i = 1;
  const points = trace.groups[0];
  const times = [0];
  for (const gate of gates) {
    let crossed = false;
    while (i < points.length) {
      const a = points[i - 1];
      const b = points[i];
      if (b[6] / trace.distance > gate.progress + .09) break;
      if (b[6] / trace.distance < gate.progress - .09) { i++; continue; }
      const da = (a[1] - gate.x) * gate.dx + (a[2] - gate.y) * gate.dy;
      const db = (b[1] - gate.x) * gate.dx + (b[2] - gate.y) * gate.dy;
      if (da <= 0 && db > 0) {
        const hit = interpolate(a, b, -da / (db - da));
        if (Math.hypot(hit[1] - gate.x, hit[2] - gate.y) < 20 && hit[0] > times.at(-1)) {
          times.push(hit[0]);
          crossed = true;
          break;
        }
      }
      i++;
    }
    if (!crossed) return null;
  }
  times.push(lap.lapMs);
  return times;
}

export function fastestSegments(laps, traces, mode) {
  if (mode === "official") return {segments: official(laps), count: laps.filter(lap => lap.sectorsMs).length};
  const count = Number(mode);
  const usable = laps.filter(lap => complete(traces[lap.number], lap)).sort((a, b) => a.lapMs - b.lapMs);
  if (!usable.length) return {segments: [], count: 0};
  const ref = traces[usable[0].number];
  const gates = Array.from({length: count - 1}, (_, i) => {
    const progress = (i + 1) / count;
    const along = progress * ref.distance;
    const middle = at(ref, 6, along);
    const left = at(ref, 6, Math.max(0, along - 3));
    const right = at(ref, 6, Math.min(ref.distance, along + 3));
    const length = Math.hypot(right[1] - left[1], right[2] - left[2]) || 1;
    return {progress, x: middle[1], y: middle[2], dx: (right[1] - left[1]) / length, dy: (right[2] - left[2]) / length};
  });
  const segments = [];
  let valid = 0;
  for (const lap of usable) {
    const times = crossingTimes(traces[lap.number], lap, gates);
    if (!times) continue;
    valid++;
    for (let i = 0; i < count; i++) {
      const start = times[i];
      const end = times[i + 1];
      const duration = end - start;
      if (!segments[i] || duration < segments[i].duration) segments[i] = {number: lap.number, start, end, duration};
    }
  }
  return {segments, count: valid};
}

function surface(canvas) {
  const {width: w, height: h} = canvas.getBoundingClientRect();
  if (!w || !h) return null;
  const dpr = window.devicePixelRatio || 1;
  canvas.width = Math.round(w * dpr);
  canvas.height = Math.round(h * dpr);
  const ctx = canvas.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.lineJoin = "round";
  ctx.lineCap = "round";
  ctx.font = "11px Segoe UI, sans-serif";
  return {ctx, w, h};
}

function line(ctx, points, toX, toY, color, width = 1) {
  ctx.beginPath();
  let active = false;
  for (const point of points) {
    const y = toY(point);
    if (y === null || !Number.isFinite(y)) { active = false; continue; }
    const x = toX(point);
    if (active) ctx.lineTo(x, y);
    else ctx.moveTo(x, y);
    active = true;
  }
  ctx.lineWidth = width;
  ctx.strokeStyle = color;
  ctx.stroke();
}

function dot(ctx, x, y, radius, color) {
  ctx.beginPath();
  ctx.arc(x, y, radius, 0, 2 * Math.PI);
  ctx.fillStyle = color;
  ctx.fill();
}

function intervalPoints(group, start, end) {
  const points = [];
  for (let i = 1; i < group.length; i++) {
    const a = group[i - 1];
    const b = group[i];
    if (b[0] < start || a[0] > end) continue;
    const span = b[0] - a[0];
    if (a[0] < start && b[0] >= start) points.push(interpolate(a, b, (start - a[0]) / span));
    else if (!points.length) points.push(a);
    if (b[0] > end) {
      points.push(interpolate(a, b, (end - a[0]) / span));
      break;
    }
    points.push(b);
  }
  return points;
}

function accelerationZones(points) {
  const zones = [];
  let current = null;
  for (const point of points) {
    const motion = point[5] < -.22 ? -1 : point[5] > .18 ? 1 : 0;
    if (current?.motion === motion) current.points.push(point);
    else {
      current = motion ? {motion, points: [point]} : null;
      if (current) zones.push(current);
    }
  }
  return zones.filter(({points: zone}) => zone.at(-1)[0] - zone[0][0] >= 180);
}

export function drawMap(canvas, traces, laps, segments, mode, cursor, best) {
  const layout = surface(canvas);
  if (!layout) return false;
  const {ctx, w, h} = layout;
  let left = Infinity, right = -Infinity, top = -Infinity, bottom = Infinity;
  const lines = laps.flatMap(lap => (traces[lap.number]?.groups || [])
    .map(points => ({points, number: lap.number})));
  for (const {points} of lines) {
    for (const [, x, y] of points) {
      left = Math.min(left, x); right = Math.max(right, x);
      bottom = Math.min(bottom, y); top = Math.max(top, y);
    }
  }
  for (let x = 16; x < w; x += 24) {
    for (let y = 16; y < h; y += 24) dot(ctx, x, y, .75, grid);
  }
  if (!lines.length) return false;
  const margin = 31;
  const scale = Math.max(.001, Math.min((w - margin * 2) / Math.max(1, right - left),
    (h - margin * 2) / Math.max(1, top - bottom)));
  const toX = point => w / 2 + (point[1] - (right + left) / 2) * scale;
  const toY = point => h / 2 - (point[2] - (top + bottom) / 2) * scale;
  ctx.globalAlpha = .68;
  for (const {points, number} of lines) line(ctx, points, toX, toY, colorFor(number), number === best?.number ? 2 : 1.15);
  ctx.globalAlpha = 1;
  if (mode === "fast") {
    for (const segment of segments) {
      for (const group of traces[segment.number]?.groups || []) {
        line(ctx, intervalPoints(group, segment.start, segment.end), toX, toY, green, 3.3);
      }
    }
  } else {
    const focus = best && traces[best.number]?.groups.length ? best.number : lines[0].number;
    for (const {points, number} of lines) {
      if (number !== focus) continue;
      for (const zone of accelerationZones(points)) {
        const color = zone.motion === -1 ? red : green;
        line(ctx, zone.points, toX, toY, color, 3.2);
        dot(ctx, toX(zone.points[0]), toY(zone.points[0]), 3.4, color);
      }
    }
  }
  const start = lines.find(({points}) => points[0][0] === 0)?.points[0];
  ctx.fillStyle = muted;
  ctx.fillText("↑ S", 13, 19);
  if (start) {
    dot(ctx, toX(start), toY(start), 5, "#eff9ff");
    ctx.fillText("CILJ", toX(start) + 8, toY(start) - 5);
  }
  for (const {number, point} of cursor || []) dot(ctx, toX(point), toY(point), 4, colorFor(number));
  const metres = scale < .35 ? 100 : scale < .9 ? 50 : 25;
  line(ctx, [[15, h - 15], [15 + scale * metres, h - 15]], p => p[0], p => p[1], muted, 1);
  ctx.fillText(`${metres} m`, 15 + scale * metres + 5, h - 11);
  return true;
}

export function drawGraph(canvas, traces, laps, metric, axis, cursorRatio, best) {
  const layout = surface(canvas);
  if (!layout) return null;
  const {ctx, w, h} = layout;
  const delta = metric === "delta";
  const byTime = axis === "time" && !delta;
  const reference = traces[best?.number] || traces[laps.find(lap => traces[lap.number]?.distance)?.number];
  const left = 43, width = Math.max(1, w - left - 15), top = 14, height = h - top - 27;
  const maxTime = Math.max(1, ...laps.map(lap => lap.lapMs));
  const x = (point, trace) => byTime ? point[0] / maxTime : point[6] / (trace.distance || 1);
  const y = (point, trace) => {
    if (!delta) return point[metric];
    if (!reference?.distance || !trace.distance) return null;
    const ref = at(reference, 6, point[6] / trace.distance * reference.distance);
    return ref ? (point[0] - ref[0]) / 1000 : null;
  };
  let min = Infinity, max = -Infinity;
  const series = [];
  for (const {number} of laps) {
    const trace = traces[number];
    if (!trace) continue;
    for (const group of trace.groups) {
      const points = group.map(point => [x(point, trace), y(point, trace)]);
      for (const [, value] of points) {
        if (value === null || !Number.isFinite(value)) continue;
        min = Math.min(min, value);
        max = Math.max(max, value);
      }
      series.push({points, number});
    }
  }
  if (!Number.isFinite(min)) return null;
  const padding = Math.max((max - min) * .06, metric === "5" ? .04 : .4);
  min -= padding;
  max += padding;
  const toX = p => left + p[0] * width;
  const toY = p => p[1] === null ? null : top + (max - p[1]) / (max - min) * height;
  ctx.fillStyle = muted;
  for (let i = 0; i <= 4; i++) {
    const yRow = top + height * i / 4;
    line(ctx, [[left, yRow], [left + width, yRow]], p => p[0], p => p[1], grid);
    ctx.textAlign = "right";
    ctx.fillText((max - (max - min) * i / 4).toFixed(metric === "5" || delta ? 1 : 0), left - 7, yRow + 4);
    const ratio = i / 4;
    ctx.textAlign = i === 4 ? "right" : "center";
    const tick = byTime ? `${(ratio * maxTime / 1000).toFixed(0)} s` : `${ratio * 100} %`;
    ctx.fillText(tick, left + width * ratio, h - 7);
  }
  for (const {points, number} of series) line(ctx, points, toX, toY, colorFor(number), number === best?.number ? 2 : 1);
  const cursor = [];
  if (cursorRatio !== null && cursorRatio >= 0 && cursorRatio <= 1) {
    const pos = left + width * cursorRatio;
    line(ctx, [[pos, top], [pos, top + height]], p => p[0], p => p[1], muted);
    for (const {number} of laps) {
      const trace = traces[number];
      if (!trace?.distance) continue;
      const point = at(trace, byTime ? 0 : 6, cursorRatio * (byTime ? maxTime : trace.distance));
      if (!point) continue;
      const value = y(point, trace);
      if (value !== null) dot(ctx, pos, toY([0, value]), 3.5, colorFor(number));
      cursor.push({number, point, value});
    }
  }
  return {left, width, cursor};
}
