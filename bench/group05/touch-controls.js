function bindGroup05TouchControls(viewer) {
  const toolbar = document.getElementById('group05-touch-controls');
  const settings = document.getElementById('controlPanel');
  const camera = viewer.camera;
  const controller = viewer.scene.screenSpaceCameraController;
  const tiltStep = Cesium.Math.toRadians(10);
  const rotateStep = Cesium.Math.toRadians(15);

  function zoom(direction) {
    const height = camera.positionCartographic.height;
    const distance = direction > 0
      ? Math.min(height * 0.25, Math.max(0, height - controller.minimumZoomDistance))
      : -height * 0.25;
    camera.zoomIn(distance);
  }

  function orient(heading, pitch) {
    camera.setView({
      orientation: {
        heading: camera.heading + heading,
        pitch: Cesium.Math.clamp(camera.pitch + pitch, -Cesium.Math.PI_OVER_TWO, 0),
        roll: camera.roll
      }
    });
  }

  const actions = {
    zoomIn: () => zoom(1),
    zoomOut: () => zoom(-1),
    tiltUp: () => orient(0, tiltStep),
    tiltDown: () => orient(0, -tiltStep),
    rotateLeft: () => orient(-rotateStep, 0),
    rotateRight: () => orient(rotateStep, 0)
  };

  toolbar.addEventListener('click', (event) => {
    const button = event.target.closest('button');
    if (!button) return;
    if (button.hasAttribute('aria-controls')) {
      settings.hidden = !settings.hidden;
      button.setAttribute('aria-expanded', String(!settings.hidden));
    } else {
      actions[button.dataset.camera]();
      viewer.scene.requestRender();
    }
  });
}
