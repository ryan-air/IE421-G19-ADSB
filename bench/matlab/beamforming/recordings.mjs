// Stable identifiers are included in dashboard links and map selections.
export const originalRecording = 'dec09-082214';
export const recordings = [
  {id: originalRecording, label: 'Dec 9 · 08:22:15 (original)', file: 'recorded-pass.json'},
  {id: 'dec08-start', label: 'Dec 8 · 21:17:31', file: 'dec08-start.json'},
  {id: 'dec08-middle', label: 'Dec 8 · 21:27:11', file: 'dec08-middle.json'},
  {id: 'dec09-later', label: 'Dec 9 · 08:25:43', file: 'dec09-later.json'}
];

export async function loadRecording(id) {
  const recording = recordings.find(item => item.id === id);
  if (!recording) throw Error('Unknown recording');
  const response = await fetch(new URL(recording.file, import.meta.url));
  if (!response.ok) throw Error('Could not load ' + recording.label);
  return response.json();
}

export function summarizePass(track) {
  const scored = track.trials.filter(row => row.status === 'scored');
  const additions = scored.flatMap(row => row.additions);
  return {
    scored: scored.length, attempted: track.trials.length,
    allBaseline: track.trials.reduce((sum, row) => sum + row.union, 0),
    baseline: scored.reduce((sum, row) => sum + row.union, 0),
    lost: scored.reduce((sum, row) => sum + row.missedByBeam, 0),
    newReplies: additions.length,
    beyondMagnitude: additions.filter(event => !event.alsoMagnitude).length,
    corroborated: additions.filter(event => event.matlab?.beam && event.matlab.rx1 === false &&
      event.matlab.rx2 === false && event.windowedSingle === false).length
  };
}
