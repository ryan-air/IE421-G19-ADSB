import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import test from 'node:test';
import {runInNewContext} from 'node:vm';

const source = readFileSync(new URL('./aircraft-filter.js', import.meta.url), 'utf8');
const window = {};
runInNewContext(readFileSync(new URL('./track-adapter.js', import.meta.url), 'utf8'), {window});

function track(category) {
  const wire = new Uint8Array(72);
  wire[52] = category;
  return window.group05Tracks.toGroup05({hex: 'A0123F', lat: 42, lon: -87, altitude: 9000}, wire);
}

function setup() {
  const element = () => ({
    addEventListener(event, handle) { this[event] = handle; },
    append(...children) { this.children = children; }
  });
  const button = element(), span = element(), rows = new Map();
  const panel = {
    querySelector: name => ({button, span})[name],
    append(label) {
      const [input, type, count] = label.children;
      rows.set(type, {input, label, count});
    }
  };
  const bind = runInNewContext(source + '\nbindAircraftFilter', {document: {createElement: element}});
  const lookup = code => ({B738: 'Large Jet', F16: 'Military'})[code] ?? 'Unknown';
  let tracks = [];
  const filter = bind(panel, lookup, () => filter.update(tracks));
  const show = next => { tracks = next; filter.update(tracks); };
  const toggle = type => {
    const {input} = rows.get(type);
    input.checked = !input.checked;
    input.change();
  };
  return {...filter, button, span, rows, show, toggle};
}

test('use the exact type when recognized, otherwise keep each ADS-B class distinct', () => {
  const {classOf} = setup();
  const classes = [0xA1, 0xA2, 0xA3, 0xA4, 0xA5, 0xA6, 0xA7, 0, 0xB1].map(track).map(classOf);
  assert.deepEqual(classes, ['Light Aircraft', 'Small (ADS-B)', 'Large (ADS-B)', 'High-vortex large (ADS-B)',
    'Heavy (ADS-B)', 'High performance (ADS-B)', 'Rotary Wing', 'Unknown', 'Unknown']);
  assert.equal(classOf({...track(0xA3), icaoType: 'B738'}), 'Large Jet');
  assert.equal(classOf({...track(0xA6), icaoType: 'F16'}), 'Military');
  assert.equal(classOf({...track(0xA5), icaoType: 'ZZZZ'}), 'Heavy (ADS-B)');
});

test('combine classes, count all tracks and restore all when clearing the last choice or using Show All', () => {
  const {button, span, rows, show, matches, toggle} = setup();
  const tracks = [0xA3, 0xA5, 0xA3, 0].map(track);
  show(tracks);
  assert.ok(tracks.every(matches));
  assert.equal(rows.get('Large (ADS-B)').count.textContent, '2');
  toggle('Large (ADS-B)');
  assert.equal(span.textContent, 'Showing 2 of 4');
  toggle('Unknown');
  assert.deepEqual(tracks.map(matches), [true, false, true, true]);
  toggle('Large (ADS-B)');
  assert.deepEqual(tracks.map(matches), [false, false, false, true]);
  toggle('Unknown');
  assert.ok(tracks.every(matches));
  toggle('Heavy (ADS-B)');
  button.click();
  assert.ok(tracks.every(matches));
  assert.equal(rows.get('Heavy (ADS-B)').input.checked, false);
});

test('high-vortex and high-performance filters stay distinct as more aircraft identify', () => {
  const {show, matches, toggle, rows, button} = setup();
  const vortex = 'High-vortex large (ADS-B)';
  const performance = 'High performance (ADS-B)';
  const fleet = [0xA4, 0xA6, 0, 0, 0, 0xA3, 0xA5, 0xA7, 0xA0].map(track);
  show(fleet);
  toggle(vortex);
  assert.deepEqual(fleet.filter(matches), [fleet[0]]);
  toggle(performance);
  assert.deepEqual(fleet.filter(matches), fleet.slice(0, 2));
  fleet.splice(2, 3, track(0xA4), track(0xA6), track(0xA6));
  show(fleet);
  assert.equal(rows.get(vortex).count.textContent, '2');
  assert.equal(rows.get(performance).count.textContent, '3');
  assert.deepEqual(fleet.filter(matches), fleet.slice(0, 5));
  toggle(vortex);
  assert.deepEqual(fleet.filter(matches), [fleet[1], fleet[3], fleet[4]]);
  button.click();
  assert.ok(fleet.every(matches));
});

test('a selected class survives missing positions and late identification without admitting unrelated tracks', () => {
  const {show, rows, toggle, matches, span} = setup();
  show([track(0xA7)]);
  toggle('Rotary Wing');
  const row = rows.get('Rotary Wing');
  show([]);
  assert.equal(row.label.hidden, false);
  assert.equal(row.count.textContent, '0');
  show([track(0)]);
  assert.equal(span.textContent, 'Showing 0 of 1');
  assert.equal(matches(track(0)), false);
  show([track(0xA7)]);
  assert.equal(row.input.checked, true);
  assert.equal(matches(track(0xA7)), true);
  assert.equal(rows.get('Unknown').label.hidden, true);
});
