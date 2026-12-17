// Positions are in wavelengths, east and north. Bearings are clockwise from north.
const byId = id => document.getElementById(id);
const radians = Math.PI / 180;
const wavelengthCm = 100 * 299792458 / 1090e6;
const traceColor = '#a4eaa3';
const signalColors = ['#f2bc76', '#81c9ed'];
const layout = byId('layout');
const count = byId('count');
const spacing = byId('spacing');
const phaseInputs = [];
const signalInputs = [];
let matlab = null;
let awaitingMatlab = false;
let submitted = null;
let lastFrame = null;
let renderPending = false;

function positions() {
  const n = Number(count.value);
  const d = Number(spacing.value);
  const radius = d / (2 * Math.sin(Math.PI / n));
  return Array.from({length: n}, (_, k) => {
    if (layout.value === 'linear') return [(k - (n - 1) / 2) * d, 0];
    const angle = 2 * Math.PI * k / n;
    return [radius * Math.cos(angle), radius * Math.sin(angle)];
  });
}

function snapshot() {
  return {
    positions: positions(),
    phases: phaseInputs.slice(0, Number(count.value)).map(input => Number(input.value)),
    bearings: signalInputs.map(input => Number(input.value))
  };
}

// Equal-amplitude coherent sum. The reference is perfect alignment of all N elements.
function arrayResponse(points, phases) {
  return Array.from({length: 361}, (_, bearing) => {
    const east = Math.sin(bearing * radians);
    const north = Math.cos(bearing * radians);
    let real = 0, imag = 0;
    points.forEach(([x, y], k) => {
      const angle = 2 * Math.PI * (x * east + y * north) + phases[k] * radians;
      real += Math.cos(angle);
      imag += Math.sin(angle);
    });
    return Math.hypot(real, imag) / points.length;
  });
}

function steerTo(bearing) {
  const east = Math.sin(bearing * radians);
  const north = Math.cos(bearing * radians);
  positions().forEach(([x, y], k) => {
    const phase = Math.round(-360 * (x * east + y * north));
    phaseInputs[k].value = ((phase + 180) % 360 + 360) % 360 - 180;
  });
  update();
}

function plotContext(id) {
  const canvas = byId(id);
  const {width, height} = canvas.getBoundingClientRect();
  const scale = window.devicePixelRatio || 1;
  const w = Math.round(width * scale), h = Math.round(height * scale);
  if (canvas.width !== w || canvas.height !== h) {
    canvas.width = w;
    canvas.height = h;
  }
  const ctx = canvas.getContext('2d');
  ctx.setTransform(scale, 0, 0, scale, 0, 0);
  ctx.clearRect(0, 0, width, height);
  ctx.font = '12px monospace';
  ctx.textBaseline = 'middle';
  ctx.textAlign = 'center';
  return {ctx, width, height};
}

function line(ctx, x1, y1, x2, y2) {
  ctx.beginPath();
  ctx.moveTo(x1, y1);
  ctx.lineTo(x2, y2);
  ctx.stroke();
}

function drawPattern(amplitude, bearings) {
  const {ctx, width, height} = plotContext('pattern');
  const cx = width / 2, cy = height / 2;
  const radius = Math.max(1, Math.min(cx, cy) - 32);
  const dbRadius = value => radius * Math.max(0, 1 + 20 * Math.log10(value) / 40);
  ctx.strokeStyle = '#40524d';
  ctx.fillStyle = '#adbbb4';
  for (let ring = 1; ring <= 4; ring++) {
    ctx.beginPath();
    ctx.arc(cx, cy, radius * ring / 4, 0, 2 * Math.PI);
    ctx.stroke();
  }
  for (let deg = 0; deg < 360; deg += 45) {
    const x = Math.sin(deg * radians), y = -Math.cos(deg * radians);
    line(ctx, cx, cy, cx + radius * x, cy + radius * y);
    ctx.fillText(deg + '°', cx + (radius + 18) * x, cy + (radius + 14) * y);
  }
  ctx.beginPath();
  amplitude.forEach((value, deg) => {
    const r = dbRadius(value);
    const x = cx + r * Math.sin(deg * radians), y = cy - r * Math.cos(deg * radians);
    if (deg === 0) ctx.moveTo(x, y);
    else ctx.lineTo(x, y);
  });
  ctx.closePath();
  ctx.fillStyle = 'rgba(164,234,163,.09)';
  ctx.fill();
  ctx.lineWidth = 2;
  ctx.strokeStyle = traceColor;
  ctx.stroke();
  ctx.lineWidth = 1;
  ctx.fillStyle = '#c4cdc8';
  for (let db = -30; db <= 0; db += 10) {
    const r = radius * (1 + db / 40);
    ctx.fillText(String(db), cx - .5 * r, cy - .866 * r - 4);
  }
  bearings.forEach((deg, i) => {
    const x = Math.sin(deg * radians), y = -Math.cos(deg * radians);
    ctx.strokeStyle = ctx.fillStyle = signalColors[i];
    ctx.setLineDash(i === 0 ? [7, 4] : [2, 4]);
    line(ctx, cx, cy, cx + radius * x, cy + radius * y);
    ctx.setLineDash([]);
    const r = dbRadius(amplitude[deg]);
    ctx.beginPath();
    ctx.arc(cx + r * x, cy + r * y, 4, 0, 2 * Math.PI);
    ctx.fill();
  });
}

function drawGeometry(points) {
  const {ctx, width, height} = plotContext('array');
  const cx = width / 2, cy = height / 2;
  const extent = axis => Math.max(.5, ...points.map(point => Math.abs(point[axis])));
  const scale = Math.min(80, (cx - 28) / extent(0), (cy - 26) / extent(1));
  ctx.strokeStyle = '#364640';
  line(ctx, 10, cy, width - 10, cy);
  line(ctx, cx, 10, cx, height - 10);
  ctx.fillStyle = '#a3b5af';
  ctx.fillText('N', cx + 10, 10);
  ctx.fillText('E', width - 10, cy - 10);
  // Keep a wavelength scale visible when larger layouts need to zoom out.
  ctx.strokeStyle = '#a3b5af';
  line(ctx, 10, height - 12, 10 + scale, height - 12);
  line(ctx, 10, height - 15, 10, height - 9);
  line(ctx, 10 + scale, height - 15, 10 + scale, height - 9);
  ctx.fillText('1 λ', 10 + scale / 2, height - 23);
  points.forEach(([x, y], k) => {
    const px = cx + x * scale, py = cy - y * scale;
    ctx.fillStyle = traceColor;
    ctx.beginPath();
    ctx.arc(px, py, 4, 0, 2 * Math.PI);
    ctx.fill();
    ctx.fillText(String(k + 1), px, py + 13);
  });
}

function display(frame, amplitude) {
  lastFrame = {frame, amplitude};
  drawPattern(amplitude, frame.bearings);
  drawGeometry(frame.positions);
  frame.bearings.forEach((deg, i) => {
    const db = 20 * Math.log10(amplitude[deg]);
    byId('gain-' + i).value = db < -80 ? '< −80 dB' : db.toFixed(1).replace('-0.0','0.0') + ' dB';
  });
}

function render() {
  renderPending = false;
  if (awaitingMatlab) return;
  const frame = snapshot();
  if (matlab) {
    submitted = frame;
    awaitingMatlab = true;
    matlab.sendEventToMATLAB('Calculate', {east: frame.positions.map(p => p[0]),
      north: frame.positions.map(p => p[1]), phases: frame.phases});
  } else {
    display(frame, arrayResponse(frame.positions, frame.phases));
  }
}

let changedWhileComputing = false;
function update() {
  phaseInputs.forEach((input, i) => {
    input.parentElement.hidden = i >= Number(count.value);
    byId('shift-' + i).value = input.value + '°';
  });
  signalInputs.forEach((input, i) => { byId('angle-' + i).value = input.value + '°'; });
  byId('distance').value = Number(spacing.value).toFixed(2) + ' λ · ' +
    (spacing.value * wavelengthCm).toFixed(1) + ' cm';
  if (awaitingMatlab) changedWhileComputing = true;
  else if (!renderPending) {
    renderPending = true;
    requestAnimationFrame(render);
  }
}

// MATLAB uihtml calls this after loading the same page used by the dashboard.
function setup(htmlComponent) {
  matlab = htmlComponent;
  byId('recorded-passes').hidden = true;
  document.querySelector('nav').hidden = true;
  matlab.addEventListener('Response', event => {
    if (!awaitingMatlab) return;
    awaitingMatlab = false;
    display(submitted, event.Data);
    if (changedWhileComputing) {
      changedWhileComputing = false;
      update();
    }
  });
  update();
}

if (window.parent !== window) document.querySelector('header').hidden = true;

for (let n = 2; n <= 12; n++) count.add(new Option(n, n));
for (let i = 0; i < 12; i++) {
  const row = document.createElement('div');
  row.className = 'phase';
  row.innerHTML = '<label for="phase-' + i + '">E' + (i + 1) + '</label>' +
    '<input id="phase-' + i + '" type="range" min="-180" max="180" value="0">' +
    '<output id="shift-' + i + '" for="phase-' + i + '"></output>';
  byId('phases').append(row);
  phaseInputs.push(row.querySelector('input'));
}
['A', 'B'].forEach((name, i) => {
  const row = document.createElement('div');
  row.className = 'source';
  row.innerHTML = '<label for="bearing-' + i + '">Signal ' + name + '</label>' +
    '<input id="bearing-' + i + '" type="range" min="0" max="359">' +
    '<output id="angle-' + i + '" for="bearing-' + i + '"></output>' +
    '<output id="gain-' + i + '" aria-label="Signal ' + name + ' response"></output>' +
    '<button aria-label="Steer to signal ' + name + '">Steer</button>';
  byId('bearings').append(row);
  signalInputs.push(row.querySelector('input'));
  row.querySelector('button').onclick = () => steerTo(Number(signalInputs[i].value));
});

function reset() {
  layout.value = 'linear';
  count.value = 6;
  spacing.value = .5;
  signalInputs[0].value = 20;
  signalInputs[1].value = 105;
  phaseInputs.forEach(input => { input.value = 0; });
  steerTo(20);
}

document.querySelector('main').addEventListener('input', update);
byId('reset').onclick = reset;
byId('zero').onclick = () => {
  phaseInputs.forEach(input => { input.value = 0; });
  update();
};
const observer = new ResizeObserver(() => {
  if (lastFrame) display(lastFrame.frame, lastFrame.amplitude);
});
observer.observe(byId('pattern'));
observer.observe(byId('array'));
reset();
