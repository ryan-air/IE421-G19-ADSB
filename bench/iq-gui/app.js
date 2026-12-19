const get = (id) => document.getElementById(id);
const form = get("builder");
const runButton = get("run");
const canvas = get("plot");
const ctx = canvas.getContext("2d");
const numberFormat = new Intl.NumberFormat();
let schema;
let runId;
let editors = {};
const source = get("source");
let pair;
let pendingSettings;
let busy = false;
let selectionId = 0;

function updateRun() {
  get("settings-file").disabled = get("preset").disabled = busy;
  get("matlab-file").disabled = busy;
  source.disabled = !schema || busy;
  get("import-panel").inert = busy;
  runButton.disabled = !schema || busy || !!pendingSettings || (source.value === "import" && !pair);
}

function applySource() {
  const importing = source.value === "import";
  get("generation").hidden = get("generation").disabled = importing;
  get("preset-control").hidden = importing;
  get("import-panel").hidden = !importing;
  get("run-label").textContent = importing ? "Analyze recording" : "Run scenario";
  get("source-help").textContent = importing
    ? "Analyze original C++ or MATLAB samples locally. No MATLAB installation needed."
    : source.value === "matlab" ? "Generate IQ with local MATLAB and decode with C++."
    : schema.matlab ? "Generate and decode IQ locally with C++."
    : "MATLAB is optional. Use Import IQ recording for existing MATLAB waveforms.";
  if (!busy) get("form-status").textContent = importing
    ? "The files stay on this computer." : "Change one setting at a time for a paired comparison.";
  applyMode();
  updateRun();
}

function closeFallback() {
  pendingSettings = null;
  get("fallback").hidden = true;
  updateRun();
}

function openSettings(data) {
  closeFallback();
  if (data.generator === "matlab" && !schema.matlab) {
    pendingSettings = data;
    const profile = data.capture_profile && data.capture_profile !== "none";
    const terrain = data.terrain && !schema.terrain;
    get("use-cpp").hidden = !!(profile || terrain);
    get("fallback-note").textContent = profile || terrain
      ? "This MATLAB setup requires " + (profile ? "a MATLAB capture profile" : "a missing terrain grid") +
        ". Import the original SigMF pair to preserve those conditions."
      : "MATLAB is unavailable. C++ can reuse the scenario settings, but the waveform and seeded traffic may differ. Import the original IQ to compare the exact same samples.";
    get("fallback").hidden = false;
    get("form-status").textContent = "Choose how to open the MATLAB setup.";
    updateRun();
    return;
  }
  applySettings(data);
  get("preset").selectedIndex = -1;
  get("form-status").textContent = data.readsb && !schema.readsb
    ? "Settings loaded. The readsb comparison is unavailable." : "Saved settings loaded.";
}

get("use-cpp").addEventListener("click", () => {
  // MATLAB seeded traffic is airborne. Avoid adding the C++ ground traffic default.
  openSettings({...pendingSettings, generator: "cpp", ground: 0, modeac_rate: 0});
  get("form-status").textContent = "C++ settings loaded. Generated samples may differ from MATLAB.";
});
get("use-pair").addEventListener("click", () => {
  closeFallback();
  source.value = "import";
  applySource();
  get("drop-zone").focus();
});
get("cancel-load").addEventListener("click", () => { closeFallback(); applySource(); });

function readsbAvailability(info) {
  const compatible = info && info["core:sample_rate"] === 2400000 &&
    ["cu8", "ci16_le"].includes(info["core:datatype"]);
  const control = get("import-readsb");
  control.disabled = !schema.readsb || !compatible;
  if (control.disabled) control.checked = false;
  get("import-options").textContent = !schema.readsb ? "Start with --readsb PATH to enable that comparison."
    : compatible ? "" : "readsb needs cu8 or cs16 at 2.4 MS/s.";
}

async function choosePair(files) {
  const id = ++selectionId;
  const summary = get("file-summary");
  pair = null;
  updateRun();
  readsbAvailability();
  summary.classList.remove("invalid");
  summary.textContent = "Checking recording…";
  try {
    const meta = files.find(f => f.name.endsWith(".sigmf-meta"));
    const data = files.find(f => f.name.endsWith(".sigmf-data"));
    if (files.length !== 2 || !meta || !data || meta.name.slice(0, -5) !== data.name.slice(0, -5)) {
      throw new Error("Choose two files with the same base name, such as flight.sigmf-meta and flight.sigmf-data.");
    }
    if (!meta.size || !data.size || meta.size > schema.maxMeta || data.size > schema.maxIQ) {
      throw new Error("Choose a nonempty pair with at most 32 MiB of metadata and 1 GiB of IQ.");
    }
    const metadata = JSON.parse(await meta.text());
    if (id !== selectionId) return;
    const info = metadata?.global;
    const width = new Map([["cu8", 2], ["ci8", 2], ["ci16_le", 4], ["cf32_le", 8]]).get(info?.["core:datatype"]);
    const rate = info?.["core:sample_rate"];
    if (!width || !Number.isFinite(rate) || rate < 2e6 || rate > 12e6 || (info["core:num_channels"] ?? 1) !== 1) {
      throw new Error("Use single-channel cu8, ci8, ci16_le or cf32_le at 2–12 MS/s.");
    }
    const samples = data.size / width;
    const stats = info["adsb:stats"];
    if (!Number.isInteger(samples) || (stats?.samples !== undefined && stats.samples !== samples)) {
      throw new Error("IQ size does not match the metadata. Check that the files belong together.");
    }
    const annotated = metadata.annotations?.some(row => row?.["adsb:hex"]);
    summary.textContent = [data.name, info["core:datatype"], numberFormat.format(rate / 1e6) + " MS/s",
      numberFormat.format(samples / rate) + " s", annotated ? "ADS-B truth included" : "Decode only · no truth"].join(" · ");
    pair = {meta, data};
    readsbAvailability(info);
  } catch (error) {
    if (id !== selectionId) return;
    summary.textContent = error instanceof SyntaxError ? "Choose a valid SigMF JSON metadata file." : error.message;
    summary.classList.add("invalid");
  }
  updateRun();
}

const zone = get("drop-zone");
zone.addEventListener("click", () => get("iq-files").click());
get("iq-files").addEventListener("change", event => {
  if (event.target.files.length) choosePair(Array.from(event.target.files));
  event.target.value = "";
});
zone.addEventListener("dragover", event => { event.preventDefault(); zone.classList.add("dragging"); });
zone.addEventListener("dragleave", () => zone.classList.remove("dragging"));
zone.addEventListener("drop", event => {
  event.preventDefault();
  zone.classList.remove("dragging");
  if (!busy) choosePair(Array.from(event.dataTransfer.files));
});

function uploadPair() {
  const options = Object.fromEntries(["retry", "readsb", "carrier"].map(k => [k, get("import-" + k).checked]));
  get("form-status").textContent = "Reading files locally…";
  return api("/api/import", {method: "POST", headers: {
    "Content-Type": "application/octet-stream", "X-IQ-Workbench": "1",
    "X-SigMF-Meta-Bytes": String(pair.meta.size), "X-IQ-Options": JSON.stringify(options),
  }, body: new Blob([pair.meta, pair.data])});
}

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function field(label, input) {
  const wrapper = element("label", label);
  wrapper.append(input);
  return wrapper;
}

function numeric(name, spec, value = spec[1]) {
  const [label, , min, max] = spec;
  const input = element("input");
  input.type = "number";
  input.name = name;
  input.min = min;
  input.max = max;
  input.step = ["aircraft", "seed", "receiver_altitude"].includes(name) ? "1" : "any";
  input.required = true;
  input.value = value;
  input.setAttribute("aria-label", label);
  return input;
}

function selection(name, choices) {
  const select = element("select");
  select.name = name;
  for (const [value, label] of choices) {
    const option = element("option", label);
    option.value = value;
    select.append(option);
  }
  return select;
}

function checkbox(name, label, checked = false) {
  const input = element("input");
  input.type = "checkbox";
  input.name = name;
  input.checked = checked;
  const wrapper = element("label");
  wrapper.append(input, document.createTextNode(label));
  return wrapper;
}

function toggleTab(name) {
  document.querySelectorAll(".tab").forEach((tab) => {
    const active = tab.dataset.tab === name;
    tab.classList.toggle("selected", active);
    tab.setAttribute("aria-current", active ? "true" : "false");
  });
  document.querySelectorAll(".panel").forEach((panel) => { panel.hidden = panel.dataset.panel !== name; });
}

// Build a CRC-clean DF17 identification frame when adding a synthetic aircraft.
function identificationFrame(address, callsign) {
  const bytes = [0x8d, address >> 16, address >> 8 & 255, address & 255, 0x20];
  const bits = Array.from(callsign.padEnd(8), (character) => (character.charCodeAt(0) & 63).toString(2).padStart(6, "0")).join("");
  for (let index = 0; index < bits.length; index += 8) bytes.push(Number.parseInt(bits.slice(index, index + 8), 2));
  let remainder = 0;
  for (const byte of bytes) {
    remainder ^= byte << 16;
    for (let bit = 0; bit < 8; bit++) {
      remainder = (remainder << 1) ^ ((remainder & 0x800000) ? 0x1fff409 : 0);
    }
  }
  bytes.push(remainder >> 16, remainder >> 8 & 255, remainder & 255);
  return bytes.map((byte) => byte.toString(16).padStart(2, "0")).join("").toUpperCase();
}

function tableEditor(title, fields, kind, limit) {
  const root = element("section", undefined, "editor");
  root.append(element("h3", title));
  if (kind === "schedule") {
    root.append(element("p", "Set the physical state and transmit time for each reply. New replies start with a valid identification frame.", "caption"));
  }
  const table = element("table", undefined, "edit-table");
  const header = table.createTHead().insertRow();
  for (const [label] of Object.values(fields)) header.append(element("th", label));
  if (kind === "schedule") header.append(element("th", "DF17 payload"));
  header.append(element("th", "Actions"));
  const body = table.createTBody();
  const wrap = element("div", undefined, "table-wrap");
  wrap.tabIndex = 0;
  wrap.setAttribute("aria-label", title);
  wrap.append(table);
  root.append(wrap);

  const add = element("button", kind === "schedule" ? "Add reply" : "Add reflector", "secondary");
  add.type = "button";
  let aircraftNumber = 0;
  const addRow = (values = {}) => {
    if (body.rows.length >= limit) return;
    const row = body.insertRow();
    for (const [key, spec] of Object.entries(fields)) {
      const input = numeric("", spec, values[key] ?? spec[1]);
      input.dataset.name = key;
      row.insertCell().append(input);
    }
    if (kind === "schedule") {
      const input = element("input");
      input.type = "text";
      input.dataset.name = "hex";
      input.required = true;
      input.maxLength = 28;
      input.pattern = "[A-Fa-f0-9]{28}";
      input.setAttribute("aria-label", "DF17 payload");
      if (values.hex) {
        input.value = values.hex;
      } else {
        aircraftNumber++;
        input.value = identificationFrame(0xA10000 + aircraftNumber, "SIM" + String(aircraftNumber).padStart(4, "0"));
      }
      row.insertCell().append(input);
    }
    const remove = element("button", "Remove", "secondary");
    remove.type = "button";
    remove.addEventListener("click", () => { row.remove(); add.disabled = false; });
    row.insertCell().append(remove);
    add.disabled = body.rows.length >= limit;
  };
  add.addEventListener("click", () => addRow());
  root.append(add);
  return {
    root,
    set(rows) { body.replaceChildren(); add.disabled = false; rows.forEach(addRow); },
    read() {
      return Array.from(body.rows, (row) => Object.fromEntries(Array.from(row.querySelectorAll("input"), (input) =>
        [input.dataset.name, input.type === "number" ? input.valueAsNumber : input.value.trim()])));
    },
  };
}

function buildPanels() {
  for (const [name, entries] of Object.entries(schema.groups)) {
    const panel = element("section", undefined, "panel");
    panel.dataset.panel = name;
    const fields = element("div", undefined, "fields");
    if (name === "Traffic") {
      const mode = selection("mode", [["seeded", "Seeded air traffic"], ["schedule", "Scheduled DF17 replies"]]);
      mode.addEventListener("change", applyMode);
      fields.append(field("Traffic source", mode));
    }
    for (const [key, spec] of Object.entries(entries)) fields.append(field(spec[0], numeric(key, spec)));
    panel.append(fields);
    const choices = element("div", undefined, "choices");
    if (name === "Traffic") {
      editors.schedule = tableEditor("Reply schedule", schema.schedule, "schedule", 1000);
      panel.append(editors.schedule.root);
    }
    if (name === "Channel") {
      choices.append(checkbox("doppler", "Geometry-derived Doppler", true), checkbox("ground_doppler", "Independent ground-echo Doppler", true));
      const terrain = checkbox("terrain", "Use local terrain elevations");
      terrain.querySelector("input").disabled = !schema.terrain;
      terrain.querySelector("input").addEventListener("change", applyMode);
      choices.append(terrain);
      panel.append(choices);
      if (!schema.terrain) panel.append(element("p", "Start with --terrain PATH to enable elevation data.", "caption"));
      else panel.append(element("p", "Terrain supplies the ground altitude. Paths outside the grid use smooth Earth.", "caption"));
      editors.reflectors = tableEditor("Fixed reflectors", schema.reflector, "reflectors", 6);
      panel.append(editors.reflectors.root);
    }
    if (name === "Transponder") {
      fields.append(field("Transmit antenna", selection("antenna", [["omni", "Omnidirectional"], ["bottom", "Belly mounted"], ["top", "Top mounted"]])));
      choices.append(checkbox("carrier", "Run carrier stability analysis"));
      panel.append(choices);
    }
    if (name === "Receiver") {
      const profile = selection("capture_profile", [["none", "Scenario settings"], ["rx1", "Local RX1 profile"], ["rx2", "Local RX2 profile"]]);
      for (const option of Array.from(profile.options).slice(1)) option.disabled = !schema.matlabProfile;
      profile.addEventListener("change", applyMode);
      fields.append(field("Capture RF profile", profile));
      fields.append(field("IQ format", selection("format", [["cu8", "cu8 · unsigned 8-bit"], ["cs8", "cs8 · signed 8-bit"],
        ["cs16", "cs16 · signed 16-bit"], ["cf32", "cf32 · 32-bit float"]])));
      const readsb = checkbox("readsb", "Compare with readsb");
      if (!schema.readsb) readsb.querySelector("input").disabled = true;
      choices.append(checkbox("noise", "Thermal noise", true), checkbox("retry", "Compare C++ timing retry"), readsb);
      panel.append(choices);
      if (!schema.readsb) panel.append(element("p", "To enable readsb, supply its executable when starting the workbench.", "caption"));
    }
    get("panels").append(panel);
  }
  toggleTab("Traffic");
}

function applyMode() {
  const scheduled = form.elements.mode.value === "schedule";
  const matlab = form.elements.generator.value === "matlab";
  editors.schedule.root.hidden = !scheduled;
  editors.schedule.root.querySelectorAll("input").forEach((input) => { input.disabled = !scheduled; });
  const seededOnly = new Set(schema.seededOnly);
  const cppOnly = new Set(schema.cppOnly);
  const measured = matlab && form.elements.capture_profile.value !== "none";
  const profileControlled = new Set(["tx_offset_sd", "tx_drift_sd", "tx_min_power", "tx_max_power", "noise_figure"]);
  form.elements.capture_profile.disabled = !matlab;
  form.elements.capture_profile.closest("label").hidden = !matlab;
  for (const name of new Set([...seededOnly, ...cppOnly, ...profileControlled])) {
    const hidden = (scheduled && seededOnly.has(name)) || (matlab && cppOnly.has(name)) ||
      (measured && profileControlled.has(name));
    form.elements[name].disabled = hidden;
    form.elements[name].closest("label").hidden = hidden;
  }
  form.elements.receiver_altitude.disabled = form.elements.terrain.checked;
  form.elements.receiver_altitude.closest("label").hidden = form.elements.terrain.checked;
  form.elements.seed.max = matlab ? 4294967295 : schema.groups.Traffic.seed[3];
}

function applySettings(preset) {
  const generator = preset.generator ?? "cpp";
  if (!["cpp", "matlab"].includes(generator)) throw new Error("The saved setup uses an unknown IQ generator.");
  if (generator === "matlab" && !schema.matlab) throw new Error("Start the workbench with --matlab PATH before opening this setup.");
  if (preset.capture_profile && preset.capture_profile !== "none" && !schema.matlabProfile) {
    throw new Error("Start the workbench with --capture-profile PATH before opening this setup.");
  }
  if (preset.terrain && !schema.terrain) throw new Error("Start with --terrain PATH to reopen this scenario.");
  form.elements.generator.value = generator;
  for (const entries of Object.values(schema.groups)) {
    for (const [key, spec] of Object.entries(entries)) form.elements[key].value = preset[key] ?? spec[1];
  }
  for (const [name, value] of Object.entries({mode: "seeded", antenna: "omni", format: "cu8", capture_profile: "none"})) {
    form.elements[name].value = preset[name] ?? value;
  }
  for (const [name, value] of Object.entries({terrain: false, doppler: true, ground_doppler: true, noise: true, carrier: false, retry: false, readsb: false})) {
    form.elements[name].checked = name === "readsb" && !schema.readsb ? false : preset[name] ?? value;
  }
  editors.schedule.set(preset.schedule?.length ? preset.schedule : schema.fixture);
  editors.reflectors.set(preset.reflectors ?? [{lat: 40.06, lon: -88.25, alt: 250, loss: 15}]);
  applySource();
}

function applyPreset() {
  closeFallback();
  const preset = schema.presets[get("preset").value];
  if (preset) applySettings({generator: form.elements.generator.value || "cpp", ...preset});
}

function config() {
  const data = {};
  for (const input of form.elements) {
    if (!input.name || input.disabled) continue;
    data[input.name] = input.type === "number" ? input.valueAsNumber :
      input.type === "checkbox" ? input.checked : input.value;
  }
  data.reflectors = editors.reflectors.read();
  if (data.mode === "schedule") data.schedule = editors.schedule.read();
  return data;
}

async function api(path, options = {}) {
  const response = await fetch(path, options);
  const data = await response.json();
  if (!response.ok) throw new Error(data.error ?? "Request failed.");
  return data;
}

function waveform() {
  const pulses = [0, 1, 3.5, 4.5, 8, 9.5, 10, 11.5, 12.5, 13];
  ctx.clearRect(0, 0, 660, 300);
  ctx.fillStyle = "#394148";
  for (let x = 40; x <= 610; x += 38) ctx.fillRect(x, 55, 1, 167);
  for (let y = 55; y <= 220; y += 33) ctx.fillRect(40, y, 570, 1);
  ctx.fillStyle = "#ffdb70";
  ctx.font = "17px system-ui";
  ctx.fillText("PREAMBLE", 43, 40);
  ctx.fillText("PAYLOAD (first bits)", 355, 40);
  ctx.fillStyle = "#b7bfc6";
  ctx.fillText("0 µs", 40, 256);
  ctx.fillText("8 µs", 337, 256);
  ctx.fillText("15 µs", 556, 256);
  ctx.strokeStyle = "#ffcc00";
  ctx.lineWidth = 3.5;
  ctx.beginPath();
  ctx.moveTo(40, 205);
  for (const position of pulses) {
    const x = 40 + position * 38;
    ctx.lineTo(x, 205);
    ctx.lineTo(x, 100);
    ctx.lineTo(x + 19, 100);
    ctx.lineTo(x + 19, 205);
  }
  ctx.lineTo(610, 205);
  ctx.stroke();
}

function geometry(points, receiver) {
  if (!points.length) return;
  get("plot-title").textContent = "Aircraft around the receiver";
  get("plot-badge").textContent = "Rendered traffic";
  get("plot-detail").textContent = "Yellow marks the receiver. Darker blue aircraft markers indicate higher altitude.";
  canvas.setAttribute("aria-label", "Aircraft positions relative to the receiver");
  ctx.clearRect(0, 0, 660, 300);
  const scaleLongitude = Math.cos(receiver[0] * Math.PI / 180);
  const coords = points.map(([lat, lon, alt]) => {
    const longitudeOffset = ((lon - receiver[1] + 540) % 360 - 180) * scaleLongitude;
    return [longitudeOffset, lat - receiver[0], alt];
  });
  const extent = Math.max(0.01, ...coords.map(([x, y]) => Math.max(Math.abs(x), Math.abs(y))));
  for (let r = 36; r <= 111; r += 36) {
    ctx.beginPath();
    ctx.arc(330, 150, r, 0, 2 * Math.PI);
    ctx.strokeStyle = "#475059";
    ctx.stroke();
  }
  for (const [x, y, alt] of coords) {
    ctx.beginPath();
    ctx.arc(330 + 112 * x / extent, 150 - 112 * y / extent, 3.6, 0, 2 * Math.PI);
    ctx.fillStyle = alt > 20000 ? "#53a2cf" : "#b0e1f7";
    ctx.fill();
  }
  ctx.beginPath();
  ctx.arc(330, 150, 7, 0, 2 * Math.PI);
  ctx.fillStyle = "#ffcc00";
  ctx.fill();
  ctx.fillStyle = "#b7bfc6";
  ctx.font = "17px system-ui";
  ctx.fillText("N", 324, 22);
}

function metric(value, label) {
  const node = element("div", undefined, "metric");
  node.append(element("strong", numberFormat.format(value)), element("span", label));
  return node;
}

function resultTable(scores) {
  const table = element("table");
  const header = table.createTHead().insertRow();
  for (const label of ["Receiver", "Matched DF17", "Unmatched"]) header.append(element("th", label));
  const body = table.createTBody();
  for (const [name, result] of Object.entries(scores)) {
    const row = body.insertRow();
    row.insertCell().textContent = name;
    row.insertCell().textContent = numberFormat.format(result.matched) + " / " + numberFormat.format(result.truth);
    row.insertCell().textContent = numberFormat.format(result.unmatched);
  }
  return table;
}

function signalBreakdown(result) {
  const details = element("details", undefined, "editor");
  details.append(element("summary", "C++ matches by signal strength"));
  const table = element("table");
  const header = table.createTHead().insertRow();
  for (const label of ["SNR (dB)", "Clean", "Collided"]) header.append(element("th", label));
  const body = table.createTBody();
  for (const {snr_lo: low, snr_hi: high, clean, collided} of result.bands) {
    if (!clean[1] && !collided[1]) continue;
    const row = body.insertRow();
    row.insertCell().textContent = low === -99 ? "< " + high : high === 99 ? "≥ " + low : low + "–" + high;
    for (const [matched, total] of [clean, collided]) {
      row.insertCell().textContent = total ? numberFormat.format(matched) + " / " + numberFormat.format(total) : "—";
    }
  }
  details.append(table);
  return details;
}

let dashboardOrigin;
let replayRun;
let startingReplay = false;

let capture;
const captureFile = get("replay-file");
const captureMember = get("replay-member");
const captureFormat = get("replay-format");
const captureRate = get("replay-rate");
const replayStatus = get("replay-status");

function selectedCapture() {
  return capture?.choices[Number(captureMember.value)];
}

function updateReplayControls() {
  const choice = selectedCapture();
  const rawReady = choice?.kind !== "iq" || ((choice.format || captureFormat.value) &&
    (choice.rate || (captureRate.value && captureRate.validity.valid)));
  get("replay-run").disabled = startingReplay || !replayRun;
  get("replay-save").textContent = ["iq", "sigmf"].includes(choice?.kind) ? "Load map and RF analysis" : "Replay file on map";
  get("replay-save").disabled = startingReplay || !choice || !rawReady;
  for (const input of [captureFile, captureMember, captureFormat, captureRate]) input.disabled = startingReplay;
}

function showCapture() {
  const choice = selectedCapture();
  const raw = choice?.kind === "iq";
  get("replay-member-field").hidden = !(capture?.choices.length > 1);
  get("replay-format-field").hidden = !raw || Boolean(choice.format);
  get("replay-rate-field").hidden = !raw || Boolean(choice.rate);
  captureFormat.value = "";
  captureRate.value = "";
  if (choice) {
    const path = {recording: "Ready for map replay.", beast: "Beast frames will be converted for replay.",
      sigmf: "IQ will be decoded using its SigMF metadata.",
      iq: raw && choice.rate ? choice.format + " IQ at " + choice.rate.toLocaleString() + " Hz will be decoded."
        : "Confirm the missing IQ settings from the receiver before replay."};
    replayStatus.textContent = choice.name + " · " + path[choice.kind];
  }
  updateReplayControls();
}

function sendReplayMessage(type, data, status) {
  if (!dashboardOrigin || startingReplay) return;
  startingReplay = true;
  updateReplayControls();
  replayStatus.textContent = status;
  window.parent.postMessage({type, ...data}, dashboardOrigin);
}

function inspectCapture() {
  const files = Array.from(captureFile.files);
  capture = undefined;
  captureMember.replaceChildren();
  showCapture();
  if (!files.length) return;
  const metadata = files.find(file => file.name.toLowerCase().endsWith(".sigmf-meta"));
  const data = files.find(file => file.name.toLowerCase().endsWith(".sigmf-data"));
  let file = files[0];
  if (metadata || data) {
    if (files.length !== 2 || !data || !metadata || data.name.slice(0, -4) !== metadata.name.slice(0, -4)) {
      replayStatus.textContent = "Choose the matching .sigmf-meta and .sigmf-data together.";
      return;
    }
    file = new Blob([metadata, data]);
  } else if (files.length !== 1) {
    replayStatus.textContent = "Choose one recording or archive at a time.";
    return;
  }
  sendReplayMessage("group05-capture-inspect", {file, name: (data || files[0]).name, offset: metadata?.size},
    "Reading local capture…");
}

function captureLabel(choice) {
  const box = choice.name.match(/(?:^|\/)((?:\d{8}T\d{6}\.\d+_)+)(rx[12])\.dat$/i);
  if (!box) return choice.name;
  const times = box[1].split("_").filter(Boolean).slice(-2);
  const display = times.map(t => t.slice(0, 4) + "-" + t.slice(4, 6) + "-" + t.slice(6, 8) +
    " " + t.slice(9, 11) + ":" + t.slice(11, 13) + ":" + t.slice(13, 15));
  return box[2].toUpperCase() + " · " + display.join(" to ");
}

window.addEventListener("message", (event) => {
  if (window.parent === window || event.source !== window.parent ||
      !/^http:\/\/(127\.0\.0\.1|localhost):[1-9][0-9]{0,4}$/.test(event.origin)) return;
  if (event.data?.type === "group05-replay-ready") {
    dashboardOrigin = event.origin;
    get("feed-replay").hidden = false;
  }
  if (event.origin !== dashboardOrigin) return;
  if (event.data?.type === "group05-capture-progress") replayStatus.textContent = event.data.message;
  if (event.data?.type === "group05-capture-choices") {
    startingReplay = false;
    capture = event.data.message;
    captureMember.replaceChildren(...capture.choices.map((choice, i) => new Option(captureLabel(choice), i)));
    showCapture();
  }
  if (event.data?.type === "group05-replay-result") {
    startingReplay = false;
    if (event.data.message) captureFile.value = "";
    get("replay-status").textContent = event.data.message || "Replay opened on the dashboard.";
    updateReplayControls();
  }
});
captureFile.addEventListener("change", inspectCapture);
captureMember.addEventListener("change", showCapture);
captureFormat.addEventListener("change", updateReplayControls);
captureRate.addEventListener("input", updateReplayControls);
get("replay-run").addEventListener("click", () =>
  sendReplayMessage("group05-replay-start", {run: replayRun}, "Starting dashboard replay…"));
get("replay-save").addEventListener("click", () => {
  const choice = selectedCapture();
  sendReplayMessage("group05-replay-start", {id: capture.id, index: Number(captureMember.value),
    format: captureFormat.value, rate: captureRate.value, kind: choice.kind},
    choice.kind === "recording" ? "Starting dashboard replay…" : "Converting " + choice.name + " for the map…");
});

function showRun(state) {
  replayRun = state.files.includes("scenario.adsbrec") ? runId : undefined;
  updateReplayControls();
  const origin = {cpp: "C++ generator", matlab: "MATLAB generator", import: "Imported IQ"}[state.generator];
  get("state-label").textContent = origin + " · " + {ready: "Complete", running: "Running", error: "Failed"}[state.status];
  get("form-status").textContent = state.stage;
  get("empty").hidden = state.status !== "running";
  get("empty").textContent = state.status === "running" ? state.stage + "…" : "";
  get("outcomes").replaceChildren();
  if (state.stats) {
    const row = element("div", undefined, "metrics");
    if (state.truth) {
      row.append(metric(state.stats.rendered, "Rendered messages"), metric(state.stats.collided, "Collided messages"));
    } else {
      row.append(metric(state.rate / 1e6, "Sample rate (MS/s)"));
    }
    row.append(metric(state.bytes / 1048576, "IQ size (MiB)"));
    get("outcomes").append(row);
    if (state.terrain) {
      const {direct_covered: covered, direct_attenuated: attenuated} = state.terrain;
      get("outcomes").append(element("p", "Terrain coverage " + covered + " / " + state.stats.transmissions +
        " transmissions · " + attenuated + " attenuated", "caption"));
    }
    geometry(state.positions, state.receiver);
  }
  if (!state.truth) {
    get("outcomes").append(element("p", "No transmission truth supplied. Showing decoded counts only.", "caption"));
    for (const [name, result] of Object.entries(state.scores)) {
      get("outcomes").append(element("p", name + " · " + numberFormat.format(result.decoded) + " DF17 decoded"));
    }
  } else if (Object.keys(state.scores).length) get("outcomes").append(resultTable(state.scores));
  if (state.scores["C++"]?.bands) get("outcomes").append(signalBreakdown(state.scores["C++"]));
  if (state.carrier) {
    const metrics = Object.entries(state.carrier).filter(([name]) => /(^n_|p50|ppm)/.test(name)).slice(0, 6);
    if (metrics.length) {
      const details = element("details", undefined, "editor");
      details.append(element("summary", "Carrier stability results"));
      const table = element("table");
      for (const [name, value] of metrics) {
        const row = table.insertRow();
        row.insertCell().textContent = name.replaceAll("_", " ");
        row.insertCell().textContent = numberFormat.format(value);
      }
      details.append(table);
      get("outcomes").append(details);
    }
  }
  get("files").replaceChildren();
  for (const file of state.files) {
    const link = element("a", file);
    link.href = "/api/runs/" + runId + "/" + file;
    link.download = file;
    if (file === "scenario.adsbrec") link.textContent = "Group 05 replay · " + file;
    get("files").append(link);
  }
  get("notes").textContent = state.notes.join("\n");
  get("matlab").hidden = state.status !== "ready" || !state.truth;
}

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (runButton.disabled) return;
  const bad = form.querySelector("input:invalid, select:invalid");
  if (bad) {
    const panel = bad.closest(".panel");
    if (panel) toggleTab(panel.dataset.panel);
    bad.reportValidity();
    return;
  }
  const settings = source.value === "import" ? null : config();
  busy = true;
  get("workbench-beam").hidden = true;
  updateRun();
  replayRun = undefined;
  updateReplayControls();
  get("matlab").hidden = true;
  get("state-label").textContent = "Starting run";
  get("outcomes").replaceChildren();
  get("files").replaceChildren();
  get("notes").textContent = "";
  get("empty").hidden = true;
  get("plot-title").textContent = "Mode S waveform";
  get("plot-badge").textContent = "Pulse timing";
  get("plot-detail").textContent = "Four preamble pulses mark the start of every Mode S reply.";
  waveform();
  try {
    const run = settings ? await api("/api/runs", {
      method: "POST", headers: {"Content-Type": "application/json", "X-IQ-Workbench": "1"},
      body: JSON.stringify(settings),
    }) : await uploadPair();
    runId = run.id;
    if (!settings) {
      const rf = get("workbench-beam");
      if (!dashboardOrigin && !schema.dashboardOrigin) rf.src = "/beam.html?view=results&run=" + runId;
      rf.hidden = Boolean(dashboardOrigin || schema.dashboardOrigin);
      if (dashboardOrigin) window.parent.postMessage({type:"group05-import-start", run:runId}, dashboardOrigin);
      else if (window === parent && schema.dashboardOrigin) {
        location.assign(schema.dashboardOrigin + '/?run=' + runId);
        return;
      }
    }
    while (true) {
      const state = await api("/api/runs/" + runId);
      showRun(state);
      if (state.status !== "running") break;
      await new Promise((resolve) => setTimeout(resolve, 450));
    }
  } catch (error) {
    get("state-label").textContent = "Run failed";
    get("form-status").textContent = error.message;
  } finally {
    busy = false;
    updateRun();
  }
});

get("matlab-file").addEventListener("change", async (event) => {
  const file = event.target.files[0];
  if (!file) return;
  busy = true;
  updateRun();
  try {
    await api("/api/runs/" + runId + "/matlab", {method: "POST",
      headers: {"Content-Type": "application/octet-stream", "X-IQ-Workbench": "1"}, body: file});
    showRun(await api("/api/runs/" + runId));
  } catch (error) {
    get("notes").textContent = error.message;
  } finally {
    event.target.value = "";
    busy = false;
    updateRun();
  }
});

get("settings-file").addEventListener("change", async (event) => {
  const file = event.target.files[0];
  if (!file) return;
  try {
    if (!schema || file.size > 1_000_000) throw new Error("Choose a saved settings file under 1 MB.");
    const data = JSON.parse(await file.text());
    if (!data || typeof data !== "object" || Array.isArray(data) || "global" in data ||
        ["schedule", "reflectors"].some((name) => data[name] !== undefined &&
          (!Array.isArray(data[name]) || data[name].some((row) => !row || typeof row !== "object" || Array.isArray(row))))) {
      throw new Error("Choose a settings.json file saved by the workbench.");
    }
    openSettings(data);
  } catch (error) {
    get("form-status").textContent = error.message;
  } finally {
    event.target.value = "";
  }
});

document.querySelectorAll(".tab").forEach((tab) => tab.addEventListener("click", () => toggleTab(tab.dataset.tab)));
form.noValidate = true;
waveform();
try {
  schema = await api("/api/schema");
  for (const name of Object.keys(schema.presets)) get("preset").append(element("option", name));
  get("preset").addEventListener("change", applyPreset);
  const matlabOption = source.querySelector('[value="matlab"]');
  matlabOption.disabled = !schema.matlab;
  if (!schema.matlab) matlabOption.textContent = "MATLAB · unavailable";
  source.addEventListener("change", () => { closeFallback(); applySource(); });
  readsbAvailability();
  buildPanels();
  applyPreset();
} catch (error) {
  get("form-status").textContent = error.message;
}
