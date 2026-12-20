// Shared by the Spring map and replay timeline. Callers select visible,
// airborne tracks with motion data before evaluating pairs.
(function () {
  function position(a) {
    return Cesium.Cartesian3.fromDegrees(a.lon, a.lat, a.alt_baro * 0.3048);
  }

  function velocity(a, origin = position(a)) {
    const speed = a.gs * 0.5144444444; // knots to m/s
    const track = Cesium.Math.toRadians(a.track);
    const local = new Cesium.Cartesian3(
      speed * Math.sin(track), speed * Math.cos(track), a.baro_rate * 0.00508
    );
    return Cesium.Matrix4.multiplyByPointAsVector(
      Cesium.Transforms.eastNorthUpToFixedFrame(origin), local, new Cesium.Cartesian3()
    );
  }

  function evaluate(A, B, params) {
    if (Boolean(A.demo) !== Boolean(B.demo)) return null;
    if (Math.abs(A.alt_baro - B.alt_baro) > params.maxVertSepFt) return null;
    const pa = position(A), pb = position(B);
    const r = Cesium.Cartesian3.subtract(pb, pa, new Cesium.Cartesian3());
    const v = Cesium.Cartesian3.subtract(velocity(B, pb), velocity(A, pa), new Cesium.Cartesian3());
    const closest = window.group05Tracks.closestApproach(r, v, params.horizonSec);
    // The Spring setting is named horizontal, but its distance is the 3D slant range.
    if (!closest || closest.d > params.maxHorizSepNM * 1852) return null;

    const {t, d} = closest;
    const sd = d / params.gaussianParams.sigmaD;
    const st = t / params.gaussianParams.sigmaT;
    const score = Math.exp(-(sd * sd + st * st));
    if (!(score > 0.2)) return null;
    const level = score > 0.8 ? 'red' : score > 0.5 ? 'orange' : 'yellow';
    return {A, B, t, d, score, level};
  }

  function detect(visible, params) {
    const alerts = [];
    for (let i = 0; i < visible.length; i++) {
      for (let j = i + 1; j < visible.length; j++) {
        const alert = evaluate(visible[i], visible[j], params);
        if (alert) alerts.push(alert);
      }
    }
    return alerts.sort((a, b) => b.score - a.score);
  }

  window.group05Conflicts = {evaluate, detect, velocity};
})();
