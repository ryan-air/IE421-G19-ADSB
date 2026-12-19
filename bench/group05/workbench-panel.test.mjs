import assert from 'node:assert/strict';
import test from 'node:test';
import {runInNewContext} from 'node:vm';
import {workbenchPanel} from './workbench-panel.mjs';

test('the default dashboard has no panel or workbench request', () => {
  assert.equal(workbenchPanel(), '');
  assert.equal(workbenchPanel(''), '');
});

test('only an explicit local HTTP origin is accepted', () => {
  for (const value of ['http://example.com:8765', 'http://localhost:0', 'http://localhost:65536',
    'http://localhost:8765/', 'http://127.0.0.1:8765" onload="bad', 'http://user@localhost:8765']) {
    assert.throws(() => workbenchPanel(value), /local origin/);
  }
  assert.match(workbenchPanel('http://localhost:8765'), /data-src="http:\/\/localhost:8765\/"/);
});

test('opening the panel twice preserves one experiment without accessing the track source', () => {
  const html = workbenchPanel('http://127.0.0.1:8765');
  assert.doesNotMatch(html, /<iframe[^>]*\ssrc=/);
  const loads = [];
  const frame = {
    dataset: {src: html.match(/data-src="([^"]+)"/)[1]},
    hasAttribute: name => name === 'src' && loads.length > 0,
    set src(value) { loads.push(value); },
  };
  const panel = {
    querySelector: name => name === 'iframe' && frame,
    showModal() { this.open = true; },
    close() { this.open = false; },
  };
  const button = () => ({addEventListener(name, callback) { this[name] = callback; }});
  const open = button(), close = button();
  const elements = {'group05-iq-panel': panel, 'group05-iq-open': open, 'group05-iq-close': close};
  const document = {getElementById: id => elements[id]};
  runInNewContext(html.match(/<script>([\s\S]+)<\/script>/)[1], {document});
  assert.deepEqual(loads, []);
  open.click();
  assert.equal(panel.open, true);
  close.click();
  assert.equal(panel.open, false);
  open.click();
  assert.deepEqual(loads, ['http://127.0.0.1:8765/']);
});

test('launch and restored recording links wait for a playback action', async () => {
  const {readFile} = await import('node:fs/promises');
  const source = await readFile(new URL('./replay-controls.js', import.meta.url), 'utf8');
  const run = '1234567890abcdef';
  for (const search of ['', '?replay=1', '?demo=helicopters', '?run=invalid', '?run=' + run]) {
    const elements = new Map();
    const frame = {dataset:{src:'http://127.0.0.1:8765/'}, addEventListener() {}, contentWindow:{postMessage() {}}};
    const document = {getElementById(id) {
      if (!elements.has(id)) elements.set(id, {hidden:true, querySelector:() => frame, addEventListener() {}});
      return elements.get(id);
    }};
    const requests = [];
    runInNewContext(source, {document, window:{addEventListener() {}}, location:{search}, URL, URLSearchParams,
      fetch: async url => { requests.push(url); throw Error('Test request captured'); }});
    const play = document.getElementById('group05-play-linked-run');
    assert.deepEqual(requests, []);
    const valid = search === '?run=' + run;
    assert.equal(play.hidden, !valid);
    if (valid) {
      await play.onclick();
      assert.deepEqual(requests, ['/api/workbench/replay/run/' + run]);
    }
  }
});
