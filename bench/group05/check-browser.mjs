import assert from 'node:assert/strict';
import {createRequire} from 'node:module';
import {resolve} from 'node:path';
import {spawn} from 'node:child_process';

const [tools, file, evidence, mode = 'replay'] = process.argv.slice(2);
if (!tools || !file || !evidence || !process.env.PLAYWRIGHT_DIR) {
  throw new Error('usage: PLAYWRIGHT_DIR=DIR node check-browser.mjs TOOLS RECORDING SCREENSHOT [replay|live|coherent]');
}
const {chromium} = createRequire(resolve(process.env.PLAYWRIGHT_DIR, 'package.json'))('playwright');
const browser = await chromium.launch({args: ['--use-gl=angle', '--use-angle=swiftshader', '--enable-unsafe-swiftshader']});
const page = await browser.newPage({viewport: {width: 1450, height: 920}});
const errors = [];
page.on('pageerror', e => errors.push(e.message));
page.on('response', r => { if (r.status() >= 400) errors.push(r.status() + ' ' + r.url()); });
let publisher;
try {
  await page.goto('http://127.0.0.1:8001/');
  await page.waitForFunction(() => window.__gateway?.synced);
  const workbench = page.locator('#group05-iq-open');
  if (await workbench.count()) {
    const panel = page.locator('#group05-iq-panel');
    assert.equal(await panel.locator('iframe').getAttribute('src'), null);
    const schemaResponse = page.waitForResponse(response => response.url().endsWith('/api/schema'));
    await workbench.click();
    const {matlab} = await (await schemaResponse).json();
    const frame = panel.frameLocator('iframe');
    const source = frame.locator('#source:enabled');
    assert.equal(await source.inputValue(), 'cpp');
    assert.equal(await source.locator('option[value="matlab"]').isEnabled(), matlab);
    const aircraft = frame.locator('input[name="aircraft"]');
    await aircraft.fill('17');
    await panel.locator('#group05-iq-close').click();
    const importButton = page.locator('#dashboard-import');
    if (await importButton.count()) {
      await importButton.click();
      const importer = page.locator('#group05-import-panel');
      await importer.frameLocator('iframe').locator('#kind').selectOption('sigmf');
      await importer.getByRole('button', {name: 'Close'}).click();
    }
    await workbench.click();
    assert.equal(await aircraft.inputValue(), '17');
    await panel.locator('#group05-iq-close').click();
    assert.ok(await page.evaluate(() => window.__gateway?.synced));
  }
  const settings = page.getByRole('button', {name: 'Settings'});
  await settings.click();
  await page.locator('.kalman-comparison summary').click();
  for (const viewport of [{width: 320, height: 568}, {width: 844, height: 390}, {width: 1450, height: 920}]) {
    await page.setViewportSize(viewport);
    const regions = ['#collisionBox', '#group05-feed-status', '#group05-activity',
      '#controlPanel', '#group05-touch-controls', '.cesium-viewer-toolbar'];
    const bounds = await Promise.all(regions.map(id => page.locator(id).boundingBox()));
    for (const [i, box] of bounds.entries()) {
      assert.ok(box && box.width > 0 && box.height > 0, regions[i] + ' must remain visible');
      assert.ok(box.x >= 0 && box.y >= 0 && box.x + box.width <= viewport.width + 1 &&
        box.y + box.height <= viewport.height + 1, regions[i] + ' must fit the viewport');
      for (const [j, other] of bounds.slice(0, i).entries()) {
        assert.ok(box.x >= other.x + other.width || other.x >= box.x + box.width ||
          box.y >= other.y + other.height || other.y >= box.y + box.height,
          regions[i] + ' overlaps ' + regions[j] + ' at ' + viewport.width + 'px');
      }
    }
  }
  await page.locator('.kalman-comparison summary').click();
  await settings.click();
  publisher = spawn(tools + (mode === 'live' ? '/adsb-live' : '/adsb-publish'), mode === 'live'
    ? ['--iq', file, '--publish', '127.0.0.1:41900', '--receiver', '41.88,-87.63']
    : [file, '--feed', '127.0.0.1:41900', '--bind', '127.0.0.1', '--speed', mode === 'coherent' ? '0.2' : '0.7'], {stdio: 'inherit'});
  const firstTrack = await page.waitForFunction(mode => {
    if (aircraftEntities.size < 3) return false;
    const a = aircraftStates.find(a => a.gs > 0 && a.flight);
    if (!a && mode !== 'coherent') return false;
    return {initial: a ? {hex:a.hex, eventNs:a.eventNs, lat:a.lat, lon:a.lon} : null};
  }, mode);
  const {initial} = await firstTrack.jsonValue();
  if (mode !== 'coherent') {
    await page.waitForFunction(initial => {
      const a = aircraftStates.find(a => a.hex === initial.hex);
      return a && BigInt(a.eventNs) > BigInt(initial.eventNs)
        && (a.lat !== initial.lat || a.lon !== initial.lon);
    }, initial);
  }
  const snapshot = await page.evaluate(() => {
    const center = aircraftStates[0];
    viewer.camera.setView({destination: Cesium.Cartesian3.fromDegrees(center.lon, center.lat, 75000)});
    return aircraftStates.map(a => {
      const entry = aircraftEntities.get(a.hex);
      const p = Cesium.Cartographic.fromCartesian(entry.position.getValue(viewer.clock.currentTime));
      return {hex:a.hex, callsign:a.flight, expected:[a.lon,a.lat,a.alt_baro*0.3048],
              rendered:[Cesium.Math.toDegrees(p.longitude),Cesium.Math.toDegrees(p.latitude),p.height],
              label:entry.label.text.getValue(), eventNs:a.eventNs};
    });
  });
  for (const row of snapshot) {
    assert.equal(row.label, row.callsign ?? row.hex);
    for (let j=0;j<3;j++) assert.ok(Math.abs(row.expected[j]-row.rendered[j])<0.001);
  }
  if (mode === 'replay') {
    await settings.click();
    await page.waitForFunction(() => new Set(aircraftStates.map(classOf)).size >= 2
      && aircraftStates.some(a => classOf(a) !== 'Unknown'));
    const filterResult = await page.evaluate(() => {
      const chosen = classOf(aircraftStates.find(a => classOf(a) !== 'Unknown'));
      const filter = document.getElementById('aircraft-filter');
      const visibleIds = () => [...aircraftEntities].filter(([, entity]) => entity.show).map(([hex]) => hex).sort();
      const inputs = [...filter.querySelectorAll('input')];
      inputs.find(input => input.value === chosen).click();
      const visible = visibleIds();
      const expected = aircraftStates.filter(a => classOf(a) === chosen).map(a => a.hex).sort();
      const forecasts = [...document.getElementById('kalman-aircraft').options].slice(2).map(o => o.value).sort();
      const conesMatch = aircraftStates.every(a => {
        const cone = coneEntities.get(a.hex + '_cone');
        return !cone || cone.show === visible.includes(a.hex);
      });
      filter.querySelector('button').click();
      return {chosen, visible, expected, forecasts, conesMatch, restored: visibleIds().length, total: aircraftEntities.size};
    });
    assert.deepEqual(filterResult.visible, filterResult.expected);
    assert.deepEqual(filterResult.forecasts, filterResult.expected);
    assert.ok(filterResult.conesMatch);
    assert.ok(filterResult.visible.length > 0 && filterResult.visible.length < filterResult.total);
    assert.equal(filterResult.restored, filterResult.total);
    console.log(JSON.stringify({filterResult}));
    const demo = page.locator('#group05-controlled-conflict');
    await demo.check();
    await page.waitForFunction(() => document.querySelector('#collisionBox').textContent.includes('DEMO 101'));
    assert.match(await page.locator('#collisionBox').innerText(), /0\.00 NM/);
    const filter = page.locator('#aircraft-filter');
    await filter.locator('label:visible input:not([value="Small Jet"])').first().check();
    // Check synchronously so a later feed render can't mask stale conflicts.
    const conflictFilter = await filter.evaluate(panel => {
      const smallJet = panel.querySelector('input[value="Small Jet"]');
      const demoShown = () => document.getElementById('collisionBox').textContent.includes('DEMO 101');
      smallJet.click();
      const combined = demoShown() && panel.querySelectorAll('input:checked').length === 2;
      smallJet.click();
      const hidden = !demoShown() && !aircraftEntities.get('demo-1').show && !coneEntities.get('demo-1_cone').show;
      return {hidden, combined};
    });
    assert.deepEqual(conflictFilter, {hidden: true, combined: true});
    await filter.getByRole('button', {name: 'Show All'}).click();
    await settings.click();
    assert.match(await page.locator('#collisionBox').innerText(), /DEMO 101/);
    const selectionErrors = await page.evaluate(() => {
      const plane = aircraftEntities.get('demo-1'), cone = coneEntities.get('demo-1_cone');
      const time = viewer.clock.currentTime;
      const target = Cesium.SceneTransforms.worldToWindowCoordinates(viewer.scene, plane.position.getValue(time));
      const boundsCenter = cone.position.getValue(time);
      const indicator = viewer.selectionIndicator.viewModel;
      const errors = [plane, cone].map(entity => {
        viewer.selectedEntity = entity;
        const pixel = indicator.computeScreenSpacePosition(boundsCenter, new Cesium.Cartesian2());
        return Cesium.Cartesian2.distance(pixel, target);
      });
      viewer.selectedEntity = undefined;
      return errors;
    });
    assert.deepEqual(selectionErrors, [0, 0], 'aircraft and cone selections should project the aircraft position');
    await demo.uncheck();
    await page.waitForFunction(() => !aircraftEntities.has('demo-1') && !aircraftEntities.has('demo-2'));
  }
  await page.waitForTimeout(700);
  await page.screenshot({path:evidence});
  if (mode !== 'live') {
    await page.waitForFunction(() => !!(window.__gateway.flags & 2) && aircraftEntities.size===0,
      null,{timeout:26000});
  }
  for (const error of errors) console.error(error);
  assert.deepEqual(errors, []);
  console.log(JSON.stringify({mode,initial,simultaneous:snapshot.length,checked:snapshot.slice(0,4),screenshot:evidence}));
} finally {
  if (publisher?.exitCode === null) publisher.kill();
  await browser.close();
}
