import {colorFor, drawGraph, drawMap, fastestSegments, formatTime, green, prepareTrace} from "./analysis.js";

const $ = id => document.getElementById(id);
const token = document.querySelector('meta[name="lap-token"]').content;
const state = {
  rides: [], ride: null, traces: {}, selected: new Set(), map: "fast", cursor: null,
  garage: {tyres: [], motors: [], revision: 0}, edit: null, timerIndex: null, drivePoll: null,
};
const labels = {STORED: "V zalogi", MOUNTED: "Montirana", USED_UP: "Porabljena", FRONT: "Spredaj", REAR: "Zadaj"};
const date = value => String(value).replace(/^(\d{4})(\d\d)(\d\d)$/, "$3.$2.$1");
const idOf = ride => JSON.stringify([ride.device, ride.id]);
let noticeTimeout;

function el(tag, value, className) {
  const node = document.createElement(tag);
  if (value !== undefined) node.textContent = value;
  if (className) node.className = className;
  return node;
}

function action(label, callback) {
  const button = el("button", label, "button secondary");
  button.type = "button";
  button.addEventListener("click", () => run(button, callback));
  return button;
}

function notice(message, error = false) {
  clearTimeout(noticeTimeout);
  $("notice").textContent = message;
  $("notice").classList.toggle("error", error);
  $("notice").hidden = false;
  noticeTimeout = setTimeout(() => { $("notice").hidden = true; }, error ? 14000 : 4500);
}

async function api(path, body) {
  const options = {};
  if (body !== undefined) {
    const file = body instanceof File;
    options.method = "POST";
    options.headers = {"Content-Type": file ? "application/octet-stream" : "application/json", "X-Lap-Timer": token};
    if (file && path === "card/import") options.headers["X-Lap-Filename"] = encodeURIComponent(body.name);
    options.body = file ? body : JSON.stringify(body);
  }
  const response = await fetch("/api/" + path, options);
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || `Napaka HTTP ${response.status}.`);
  return data;
}

async function run(button, work, onError = error => notice(error.message, true)) {
  if (button) button.disabled = true;
  try { await work(); }
  catch (error) { onError(error); }
  finally { if (button) button.disabled = false; }
}

function navigation() {
  const route = ["analysis", "garage", "backup"].includes(location.hash.slice(1)) ? location.hash.slice(1) : "analysis";
  document.querySelectorAll(".page").forEach(page => { page.hidden = page.id !== route; });
  document.querySelectorAll("[data-page]").forEach(link => {
    if (link.dataset.page === route) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  });
  if (route === "analysis") requestAnimationFrame(draw);
  if (route === "garage") run(null, loadGarage);
  if (route === "backup") run(null, driveStatus);
}

function swatch(text, color, shape = "swatch") {
  const item = el("span", undefined, "legend-item");
  const mark = el("i", undefined, shape);
  mark.style.setProperty("--lap-color", color);
  item.append(mark, document.createTextNode(text));
  return item;
}

function emptyRow(body, message, columns) {
  const cell = el("td", message);
  cell.colSpan = columns;
  body.append(el("tr"));
  body.lastChild.append(cell);
}

function updateLaps() {
  const body = $("lap-rows");
  body.replaceChildren();
  const all = state.ride?.laps || [];
  const fastest = Math.min(...all.map(lap => lap.lapMs));
  for (const lap of all) {
    const row = el("tr");
    const control = el("label");
    const input = el("input");
    input.type = "checkbox";
    input.checked = state.selected.has(lap.number);
    input.setAttribute("aria-label", `Krog ${lap.number}`);
    input.addEventListener("change", () => {
      if (input.checked) state.selected.add(lap.number);
      else state.selected.delete(lap.number);
      renderAnalysis();
    });
    const dot = el("i", undefined, "lap-dot");
    dot.style.setProperty("--lap-color", colorFor(lap.number));
    control.append(input, dot, document.createTextNode(String(lap.number).padStart(2, "0")));
    const cell = el("td");
    cell.append(control);
    const diff = (lap.lapMs - fastest) / 1000;
    row.append(cell, el("td", (lap.sectorsMs ? "" : "≈ ") + formatTime(lap.lapMs), diff ? undefined : "winning"),
      el("td", diff ? `+${diff.toFixed(3)}` : "–"), el("td", state.traces[lap.number]?.groups.length ? "✓" : "–"));
    body.append(row);
  }
  if (!all.length) emptyRow(body, "Vožnja še nima zaključenih krogov.", 4);
}

const selectedLaps = () => (state.ride?.laps || []).filter(lap => state.selected.has(lap.number));
const bestOf = laps => laps.reduce((best, lap) => !best || lap.lapMs < best.lapMs ? lap : best, null);

function renderAnalysis() {
  if (!state.ride) return;
  const laps = selectedLaps();
  const best = bestOf(laps);
  const mode = $("segment-mode").value;
  const {segments, count} = fastestSegments(laps, state.traces, mode);
  state.segments = segments;
  $("best-time").textContent = (best && !best.sectorsMs ? "≈ " : "") + formatTime(best?.lapMs);
  $("best-label").textContent = best ? `Krog ${best.number}` : "Izberi krog";
  $("ideal-time").textContent = formatTime(segments.length ? segments.reduce((sum, segment) => sum + segment.duration, 0) : NaN);
  $("ideal-label").textContent = mode === "official" ? "Najhitrejši sektorji timerja" : `Ocena GPS · ${count}/${laps.length} ustreznih krogov`;
  $("selection-count").textContent = `${laps.length} / ${state.ride.laps.length}`;
  $("sample-count").textContent = `${state.ride.gpsCount.toLocaleString("sl")} GPS vzorcev`;
  $("imu-rate").textContent = state.ride.imuHz ? `${state.ride.imuHz.toLocaleString("sl")} Hz` : "–";
  const rows = $("segment-rows");
  rows.replaceChildren();
  for (const [index, segment] of segments.entries()) {
    const row = el("tr");
    row.append(el("td", `${mode === "official" ? "S" : ""}${index + 1}`),
      el("td", `Krog ${segment.number}`), el("td", formatTime(segment.duration), "winning"));
    rows.append(row);
  }
  if (!segments.length) {
    const reason = mode === "official" ? "Za izbrane kroge ni shranjenih uradnih sektorjev." : "Za ta izračun potrebuješ celotno sled GPS.";
    emptyRow(rows, laps.length ? reason : "Izberi kroge.", 3);
  }
  $("telemetry-warnings").textContent = state.ride.warnings.join(" ");
  $("lap-legend").replaceChildren(...laps.map(lap => swatch(`Krog ${lap.number}`, colorFor(lap.number))));
  $("axis").disabled = $("metric").value === "delta";
  $("map-legend").replaceChildren(...(state.map === "fast"
    ? [swatch("Najhitrejši odsek", green), swatch("Izbrane linije", "#9aacb7")]
    : [swatch("Ocenjeni začetek zaviranja / upočasnjevanja", "#ffa08c", "lap-dot"),
      swatch("Ocenjeni začetek pospeševanja", green, "lap-dot")]));
  const focus = best && state.traces[best.number]?.groups.length ? best.number :
    laps.find(lap => state.traces[lap.number]?.groups.length)?.number;
  $("map-caption").textContent = state.map === "fast" ? "GPS in ocena krivulje med meritvami" :
    focus ? `Krog ${focus} · območja po vzdolžnem pospešku IMU` : "Območja po vzdolžnem pospešku IMU";
  requestAnimationFrame(draw);
}

function draw() {
  if (!state.ride || $("analysis").hidden) return;
  const laps = selectedLaps();
  const best = bestOf(laps);
  const graph = drawGraph($("graph"), state.traces, laps, $("metric").value, $("axis").value, state.cursor, best);
  $("graph-empty").hidden = !!graph;
  $("map-empty").hidden = drawMap($("map"), state.traces, laps, state.segments || [], state.map, graph?.cursor, best);
  state.graph = graph;
  const cursor = graph?.cursor || [];
  $("graph-readout").textContent = cursor.length
    ? cursor.slice(0, 5).map(({number, value}) => `K${number} ${value === null ? "–" : value.toFixed(2)}`).join("  ·  ")
    : "Premakni kazalec po grafu za primerjavo.";
}

async function loadRide(device, id) {
  const selection = `${device}:${id}`;
  state.loading = selection;
  const data = await api("analysis?" + new URLSearchParams({device, id}));
  if (state.loading !== selection) return;
  state.ride = data;
  state.selected = new Set(data.laps.map(lap => lap.number));
  state.traces = Object.fromEntries(Object.entries(data.traces).map(([number, groups]) => [number, prepareTrace(groups)]));
  state.cursor = null;
  $("ride").value = idOf({device, id});
  $("ride-note").textContent = [data.session.track, data.session.day ? date(data.session.day) : "", device === "DEMO-PC" ? "Simulacija" : device]
    .filter(Boolean).join("  ·  ");
  $("empty-analysis").hidden = true;
  $("workstation").hidden = false;
  updateLaps();
  renderAnalysis();
}

async function loadRides(preferred) {
  const before = $("ride").value;
  state.rides = await api("rides");
  $("ride").replaceChildren(...state.rides.map(ride => {
    const option = el("option", [ride.track, ride.day && date(ride.day), `vožnja ${ride.number}`].filter(Boolean).join(" · "));
    option.value = idOf(ride);
    return option;
  }));
  $("ride").hidden = !state.rides.length;
  if (state.rides.length) {
    const ride = preferred || state.rides.find(item => idOf(item) === before) || state.rides[0];
    await loadRide(ride.device, ride.id);
  } else {
    state.ride = null;
    $("ride-note").textContent = "Časi, linije in telemetrija";
    $("empty-analysis").hidden = false;
    $("workstation").hidden = true;
  }
}

function timerAddress() { return $("timer-address").value.trim(); }

function timerStatus(message) { $("timer-status").textContent = message; }

function renderTimer(data) {
  state.timerIndex = {...data, address: timerAddress()};
  const container = $("timer-rides");
  container.replaceChildren();
  timerStatus(`${data.device} · ${data.sessions.length} voženj${data.storageError ? " · Timer javlja napako shranjevanja." : ""}`);
  for (const ride of [...data.sessions].reverse()) {
    const row = el("div", undefined, "file-row");
    const label = el("div");
    label.append(el("strong", ride.track || "Vožnja"), el("small", `${ride.day ? date(ride.day) + " · " : ""}${ride.lapCount} krogov`));
    const button = action("Prenesi", async () => {
      timerStatus("Prenašam čase in telemetrijo…");
      try {
        const result = await api("timer/import", {address: state.timerIndex.address, device: data.device, id: ride.id});
        await loadRides(result);
        $("timer-dialog").close();
        location.hash = "analysis";
        notice(result.warning ? `Časi so shranjeni. ${result.warning}` : "Vožnja je shranjena.", !!result.warning);
      } catch (error) { timerStatus(error.message); }
    });
    row.append(label, button);
    container.append(row);
  }
}

async function queryTimer(connect) {
  $("timer-rides").replaceChildren();
  const address = timerAddress();
  timerStatus(connect ? "Povezujem se z omrežjem timerja…" : "Berem vožnje…");
  const data = await api(connect ? "timer/connect" : "timer/list", {
    address, ssid: $("ssid").value, password: connect ? $("wifi-password").value : "",
  });
  $("wifi-password").value = "";
  renderTimer(data);
}

async function loadGarage() {
  state.garage = await api("garage");
  showGarage();
}

const eur = new Intl.NumberFormat("sl", {style: "currency", currency: "EUR"});
const decimal = new Intl.NumberFormat("sl", {maximumFractionDigits: 2});

function showGarage() {
  const search = $("tyre-search").value.toLocaleLowerCase("sl");
  const filter = $("tyre-filter").value;
  const tyres = state.garage.tyres.filter(tyre => (!filter || (tyre.status || "MOUNTED") === filter) &&
    [tyre.id, tyre.brand, tyre.model, tyre.compound, tyre.dimension, tyre.dot, tyre.rawCode, tyre.pieceLabel]
      .join(" ").toLocaleLowerCase("sl").includes(search));
  $("inventory-count").textContent = `${tyres.length} od ${state.garage.tyres.length}`;
  const body = $("tyre-rows");
  body.replaceChildren();
  for (const tyre of [...tyres].reverse()) {
    const row = el("tr");
    const details = el("td");
    details.append(el("strong", [tyre.brand, tyre.model, tyre.compound].filter(Boolean).join(" ")));
    details.append(el("div", [tyre.dimension || tyre.size, tyre.dot && `DOT ${tyre.dot}`, tyre.pieceLabel].filter(Boolean).join(" · "), "data-note"));
    const edit = el("td");
    edit.append(action("Uredi", () => openTyre(tyre)));
    row.append(el("td", `#${tyre.id}`), details, el("td", labels[tyre.position] || "–"),
      el("td", labels[tyre.status || "MOUNTED"] || "–"),
      el("td", tyre.initialKmKnown === false ? `${decimal.format(tyre.currentKm || 0)} km + neznani` : `${decimal.format(tyre.currentKm || 0)} km`),
      el("td", eur.format(tyre.purchasePrice || 0)), edit);
    body.append(row);
  }
  if (!tyres.length) emptyRow(body, "Ni gum za prikaz.", 7);
}

function openTyre(tyre = null) {
  state.edit = {id: tyre?.id ?? null, revision: state.garage.revision};
  $("tyre-error").textContent = "";
  $("tyre-dialog-title").textContent = tyre ? `Uredi gumo #${tyre.id}` : "Dodaj gumo";
  const defaults = {initialKm: 0, purchasePrice: 0, conditionPercent: 100, status: "STORED", position: "REAR"};
  const mounted = tyre && (tyre.status || "MOUNTED") === "MOUNTED";
  for (const field of $("tyre-form").elements) {
    if (!field.name) continue;
    if (field.type === "checkbox") field.checked = tyre?.[field.name] ?? true;
    else field.value = (mounted && field.name === "status") ? "MOUNTED" : tyre?.[field.name] ?? defaults[field.name] ?? "";
    field.disabled = !!mounted && (field.name === "status" || field.name === "position");
  }
  $("tyre-dialog").showModal();
}

async function saveTyre() {
  const form = $("tyre-form");
  const fields = Object.fromEntries(new FormData(form));
  fields.initialKmKnown = form.elements.initialKmKnown.checked;
  await api("garage/tyre", {...fields, ...state.edit});
  await loadGarage();
  $("tyre-dialog").close();
  notice("Guma je shranjena.");
}

async function driveStatus() {
  const drive = await api("drive");
  $("drive-account").textContent = drive.pending ? "Dokončaj prijavo v brskalniku." :
    drive.account ? `Povezan račun · ${drive.account}` : drive.message || "Račun ni povezan.";
  $("drive-connect").textContent = drive.account ? "Zamenjaj Google račun" : "Dodaj Google račun";
  $("drive-disconnect").hidden = !drive.account;
  $("drive-upload").disabled = !drive.account;
  $("drive-list").disabled = !drive.account;
  if (!drive.configured) $("drive-setup").open = true;
  return drive;
}

async function driveLogin() {
  const drive = await driveStatus();
  if (!drive.configured) {
    $("drive-setup").open = true;
    throw new Error("Izberi Google OAuth JSON za namizno aplikacijo.");
  }
  const login = await api("drive/connect", {});
  if (!login.opened && login.url) {
    const link = el("a", "Odpri prijavo v Google", "button primary");
    link.href = login.url;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    $("drive-files").replaceChildren(link);
  }
  await driveStatus();
  clearInterval(state.drivePoll);
  state.drivePoll = setInterval(() => run(null, async () => {
    if (!(await driveStatus()).pending) {
      clearInterval(state.drivePoll);
      $("drive-files").replaceChildren();
    }
  }), 1800);
}

async function reloadAfterRestore(message) {
  await Promise.all([loadGarage(), loadRides()]);
  notice(message);
}

async function showDriveFiles() {
  const files = await api("drive/list");
  const container = $("drive-files");
  container.replaceChildren();
  for (const file of files) {
    const row = el("div", undefined, "file-row");
    const info = el("div", file.name);
    if (file.modifiedTime) info.append(el("small", new Date(file.modifiedTime).toLocaleString("sl")));
    row.append(info, action("Obnovi", async () => {
      if (!confirm(`Zamenjam lokalno bazo s kopijo ${file.name}?`)) return;
      await api("drive/restore", {id: file.id});
      await reloadAfterRestore("Baza je obnovljena iz Google Drive.");
    }));
    container.append(row);
  }
  if (!files.length) container.append(el("p", "Na Google Drive še ni namiznih kopij."));
}

function fileAction(id, callback) {
  $(id).addEventListener("change", () => {
    const file = $(id).files[0];
    $(id).value = "";
    if (file) run(null, () => callback(file));
  });
}

async function importCard(files) {
  const csv = files.filter(file => file.name.toLowerCase().endsWith(".csv"));
  const inputs = [$("card-files"), $("card-folder")];
  const status = $("card-status");
  const errors = $("card-errors");
  errors.replaceChildren();
  errors.hidden = true;
  for (const input of inputs) input.disabled = true;
  let latest;
  let imported = 0;
  try {
    for (const [index, file] of csv.entries()) {
      status.textContent = `Uvažam ${index + 1}/${csv.length} · ${file.name}`;
      try {
        latest = await api("card/import", file);
        imported++;
      } catch (error) {
        errors.append(el("li", `${file.name} · ${error.message}`));
        errors.hidden = false;
      }
    }
    if (latest) await loadRides(latest);
    status.textContent = csv.length ? `Uvoženih datotek: ${imported}/${csv.length}.` : "V izbranem mestu ni datotek CSV.";
    if (latest && !errors.childElementCount) {
      $("card-dialog").close();
      notice(status.textContent);
    }
  } finally {
    for (const input of inputs) input.disabled = false;
  }
}

window.addEventListener("hashchange", navigation);
new ResizeObserver(() => requestAnimationFrame(draw)).observe($("map"));
$("demo").addEventListener("click", () => run($("demo"), async () => loadRides(await api("demo", {}))));
$("ride").addEventListener("change", () => run(null, () => loadRide(...JSON.parse($("ride").value))));
$("pick-all").addEventListener("click", () => {
  if (state.ride) state.selected = new Set(state.ride.laps.map(lap => lap.number));
  updateLaps(); renderAnalysis();
});
$("pick-best").addEventListener("click", () => {
  if (state.ride) state.selected = new Set([...state.ride.laps].sort((a, b) => a.lapMs - b.lapMs).slice(0, 3).map(lap => lap.number));
  updateLaps(); renderAnalysis();
});
for (const id of ["segment-mode", "metric", "axis"]) $(id).addEventListener("change", renderAnalysis);
$("map-modes").addEventListener("click", event => {
  const mode = event.target.dataset.map;
  if (!mode) return;
  state.map = mode;
  $("map-modes").querySelectorAll("button").forEach(button => button.setAttribute("aria-pressed", String(button.dataset.map === mode)));
  renderAnalysis();
});
$("graph").addEventListener("pointermove", event => {
  if (!state.graph) return;
  state.cursor = (event.offsetX - state.graph.left) / state.graph.width;
  requestAnimationFrame(draw);
});
$("graph").addEventListener("pointerleave", () => { state.cursor = null; requestAnimationFrame(draw); });
$("open-timer").addEventListener("click", () => $("timer-dialog").showModal());
$("open-card").addEventListener("click", () => $("card-dialog").showModal());
for (const id of ["card-files", "card-folder"]) $(id).addEventListener("change", () => {
  const files = Array.from($(id).files);
  $(id).value = "";
  if (files.length) run(null, () => importCard(files), error => { $("card-status").textContent = error.message; });
});
$("quit").addEventListener("click", () => run($("quit"), async () => {
  await api("quit", {});
  const message = el("main");
  message.append(el("h1", "Lap Timer je zaprt"), el("p", "To okno lahko zapreš."));
  document.body.replaceChildren(message);
  window.close();
}));
$("timer-form").addEventListener("submit", event => {
  event.preventDefault();
  run($("wifi-connect"), () => queryTimer(true), error => timerStatus(error.message));
});
$("timer-list").addEventListener("click", () => run($("timer-list"), () => queryTimer(false), error => timerStatus(error.message)));
$("new-tyre").addEventListener("click", () => run($("new-tyre"), async () => { await loadGarage(); openTyre(); }));
$("tyre-search").addEventListener("input", showGarage);
$("tyre-filter").addEventListener("change", showGarage);
$("tyre-form").addEventListener("submit", event => {
  event.preventDefault();
  run($("tyre-save"), saveTyre, error => { $("tyre-error").textContent = error.message; });
});
$("drive-connect").addEventListener("click", () => run($("drive-connect"), driveLogin));
$("drive-disconnect").addEventListener("click", () => run(null, async () => {
  await api("drive/disconnect", {});
  $("drive-files").replaceChildren();
  await driveStatus();
}));
$("drive-list").addEventListener("click", () => run($("drive-list"), showDriveFiles));
$("drive-upload").addEventListener("click", () => run($("drive-upload"), async () => {
  const file = await api("drive/upload", {});
  notice(`Kopija je shranjena na Google Drive · ${file.name}`);
  await showDriveFiles();
}));
fileAction("drive-config", async file => {
  await api("drive/config", file);
  $("drive-setup").open = false;
  await driveStatus();
  notice("Google OAuth je nastavljen.");
});
fileAction("restore-file", async file => {
  if (!confirm(`Zamenjam lokalno bazo s kopijo ${file.name}?`)) return;
  await api("restore", file);
  await reloadAfterRestore("Namizna baza je obnovljena.");
});
fileAction("import-android", async file => {
  if (!confirm("Zamenjam lokalno evidenco garaže in druge zapise iz Androidove kopije?")) return;
  await api("garage/import", file);
  await loadGarage();
  notice("Androidova kopija je uvožena.");
});
navigation();
run(null, () => loadRides());
