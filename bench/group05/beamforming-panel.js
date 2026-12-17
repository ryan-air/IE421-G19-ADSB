(() => {
  const panel = document.getElementById('beamforming-panel');
  const frame = panel.querySelector('iframe');
  const launcher = document.getElementById('beamforming-open');

  function openLab() {
    if (!frame.hasAttribute('src')) frame.src = 'beamforming/beamforming.html';
    panel.showModal();
  }

  launcher.addEventListener('click', openLab);
  panel.addEventListener('close', () => {
    const url = new URL(location.href);
    if (['beamforming', 'recorded'].includes(url.searchParams.get('lab'))) {
      if (url.searchParams.get('lab') === 'recorded') {
        url.searchParams.delete('recording');
        url.searchParams.delete('track');
      }
      url.searchParams.delete('lab');
      history.replaceState(null, '', url);
    }
    launcher.focus();
  });
  const params = new URLSearchParams(location.search);
  if (params.get('lab') === 'recorded') {
    const query = new URLSearchParams();
    for (const name of ['recording', 'track']) {
      if (params.has(name)) query.set(name, params.get(name));
    }
    frame.src = 'beamforming/recorded.html?' + query;
    openLab();
  } else if (params.get('lab') === 'beamforming') {
    openLab();
  }
})();
