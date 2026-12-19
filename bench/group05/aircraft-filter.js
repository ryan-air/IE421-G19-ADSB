// Exact designators and broadcast size classes describe different things.
// Keep the source labels so a large aircraft isn't automatically called a jet.
function bindAircraftFilter(panel, lookup, onChange) {
  const reset = panel.querySelector('button');
  const summary = panel.querySelector('span');
  const rows = new Map();
  const selected = new Set(); // No restrictions means show every type, including new arrivals.

  function classOf(aircraft) {
    const exact = aircraft.icaoType && lookup(aircraft.icaoType);
    if (exact && exact !== 'Unknown') return exact;
    return aircraft.emitterClass || 'Unknown';
  }

  function matches(aircraft) {
    return !selected.size || selected.has(classOf(aircraft));
  }

  function addRow(type) {
    const label = document.createElement('label');
    const input = document.createElement('input');
    input.type = 'checkbox';
    input.value = type;
    input.addEventListener('change', () => {
      if (input.checked) selected.add(type);
      else selected.delete(type);
      onChange();
    });
    const count = document.createElement('span');
    label.append(input, type, count);
    panel.append(label);
    rows.set(type, {label, input, count});
  }

  reset.addEventListener('click', () => {
    selected.clear();
    onChange();
  });

  // Count the unfiltered snapshot. Keep checked rows available through gaps,
  // and reuse their inputs so incoming reports don't interrupt a click.
  function update(tracks) {
    const counts = new Map();
    for (const aircraft of tracks) {
      const type = classOf(aircraft);
      counts.set(type, (counts.get(type) || 0) + 1);
      if (!rows.has(type)) addRow(type);
    }
    let shown = 0;
    for (const [type, {label, input, count}] of rows) {
      const n = counts.get(type) || 0;
      input.checked = selected.has(type);
      label.hidden = !n && !input.checked;
      if (!selected.size || input.checked) shown += n;
      if (count.textContent !== String(n)) count.textContent = String(n);
    }
    reset.disabled = !selected.size;
    const text = tracks.length ? 'Showing ' + shown + ' of ' + tracks.length : 'No aircraft in feed';
    if (summary.textContent !== text) summary.textContent = text;
  }

  return {classOf, matches, update};
}
