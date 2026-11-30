// The small synthetic valley matches the Workbench demo's terrain parameters.
const STUDIO_GROUND_DEM = (() => {
  const size = 121;
  const wavelength = 5500;
  const k = 2 * Math.PI / wavelength;
  const harmonic = k / 1.618;
  const elevation = [];
  for (let j = 0; j < size; j++) {
    const north = -12000 + j * 200;
    for (let i = 0; i < size; i++) {
      const east = -12000 + i * 200;
      elevation.push(Math.round(1000 * (-200 + 117 * Math.sin(k * east) * Math.cos(k * north)
        + 78 * Math.sin(harmonic * east + 0.5 * harmonic * north))) / 1000);
    }
  }
  return {lat0: 35, lon0: -105, base_m: 850, x_min_m: -12000, y_min_m: -12000,
    dx_m: 200, dy_m: 200, nx: size, ny: size, elevation_m: elevation};
})();
const SURVEY_MODEL_URI = "../studio/king-farm/models/synth_light_aircraft.glb";
