// Keep each pair's button in place as new reports update its score and positions.
function bindConflictNotices(box, focusPair, classify) {
  const heading = document.createElement('h3');
  const summary = document.createElement('button');
  summary.type = 'button';
  const list = document.createElement('ul');
  box.replaceChildren(heading, list);
  const rows = new Map();
  let singlePair;
  summary.addEventListener('click', () => {
    if (singlePair) focusPair(singlePair.A, singlePair.B);
  });

  function makeRow() {
    const item = document.createElement('li');
    const button = document.createElement('button');
    button.type = 'button';
    const names = document.createElement('span');
    names.className = 'flight-info';
    const detail = document.createElement('span');
    detail.className = 'risk-info';
    button.append(names, detail);
    item.append(button);
    const row = {item, button, names, detail};
    button.addEventListener('click', () => focusPair(row.alert.A, row.alert.B));
    return row;
  }

  return alerts => {
    singlePair = alerts.length === 1 ? alerts[0] : null;
    if (singlePair) {
      summary.textContent = '⚠ 1 Potential Conflict';
      summary.title = 'Show both aircraft on the map';
      if (summary.parentNode !== heading) heading.replaceChildren(summary);
    } else {
      heading.textContent = alerts.length ? '⚠ ' + alerts.length + ' Potential Conflicts' : '✓ No Conflicts Detected';
    }
    const present = new Set();
    alerts.forEach((alert, index) => {
      const {A, B, score, t, d} = alert;
      const key = [A.hex, B.hex].sort().join('/');
      present.add(key);
      let row = rows.get(key);
      if (!row) {
        row = makeRow();
        rows.set(key, row);
      }
      row.alert = alert;
      row.item.className = score > 0.8 ? 'risk-high' : score > 0.5 ? 'risk-medium' : 'risk-low';
      row.names.textContent = A.label + ' ⇄ ' + B.label;
      row.button.title = 'Show ' + A.label + ' and ' + B.label + ' on the map';
      row.detail.textContent = 'Score: ' + (score * 100).toFixed(1) + '%\nCPA in ' + t.toFixed(1) +
        's at ' + (d / 1852).toFixed(2) + ' NM\nTypes: ' + classify(A) + ' ⇄ ' + classify(B);
      if (list.children[index] !== row.item) list.insertBefore(row.item, list.children[index] || null);
    });
    for (const [key, row] of rows) {
      if (present.has(key)) continue;
      row.item.remove();
      rows.delete(key);
    }
  };
}
