/* Sabino Canyon 3D Flight Studio (Epic 2):
 * Real USGS 3DEP terrain mesh (zero external requests), 4 camera views,
 * live Canvas Glass PFD HUD, 4 instant surface palettes (EO / illustrative MWIR / LWIR / Range),
 * guided 40 s canyon flyby + Mark/Recall + manual pilot with live DEM AGL clearance.
 */
(async function () {
  "use strict";
  if (new URLSearchParams(window.location.search).get("embed") === "1") {
    document.body.classList.add("embed-mode");
  }

  const $ = (id) => document.getElementById(id);
  const badge = $("surfaceBadge");
  const statusLine = $("statusLine");
  const pfdWrap = $("pfdWrap");
  const pfdCanvas = $("pfdCanvas");
  const pfdCtx = pfdCanvas.getContext("2d");

  const SURFACE_META = {
    eo: { label: "EO · Natural Desert Relief (USGS 3DEP shaded terrain)", warn: false, bg: "#97bad8" },
    mwir: { label: "MWIR (3–5 µm) · Illustrative solar-aspect view — not calibrated radiometry", warn: true, bg: "#141820" },
    lwir: { label: "LWIR (8–14 µm) · Illustrative elevation/thermal palette — not calibrated radiometry", warn: true, bg: "#120c1c" },
    range: { label: "Elevation / Range Relief (766–1,636 m NAVD88, 50 m contours)", warn: false, bg: "#0d1a28" },
  };

  function decodeDem(grid) {
    const bin = atob(grid.z_b64);
    const bytes = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
    const dv = new DataView(bytes.buffer);
    const count = grid.nx * grid.ny;
    const out = new Float32Array(count);
    for (let i = 0; i < count; i++) {
      out[i] = grid.z_offset_m + dv.getUint16(i * 2, true) * grid.z_scale_m;
    }
    return out;
  }

  function bilinearElevation(zArr, grid, east, north) {
    const fx = (east - grid.x_min_m) / grid.dx_m;
    const fy = (north - grid.y_min_m) / grid.dy_m;
    const ix = Math.max(0, Math.min(grid.nx - 2, Math.floor(fx)));
    const iy = Math.max(0, Math.min(grid.ny - 2, Math.floor(fy)));
    const tx = Math.max(0, Math.min(1, fx - ix));
    const ty = Math.max(0, Math.min(1, fy - iy));
    const i00 = iy * grid.nx + ix;
    const z00 = zArr[i00], z10 = zArr[i00 + 1];
    const z01 = zArr[i00 + grid.nx], z11 = zArr[i00 + grid.nx + 1];
    return (z00 * (1 - tx) + z10 * tx) * (1 - ty) + (z01 * (1 - tx) + z11 * tx) * ty;
  }

  function lerp(a, b, t) { return a + (b - a) * t; }
  function clamp01(v) { return Math.max(0, Math.min(1, v)); }

  function buildSurfaceTexture(mode, zArr, grid) {
    const w = grid.nx, h = grid.ny;
    const canvas = document.createElement("canvas");
    canvas.width = w;
    canvas.height = h;
    const ctx = canvas.getContext("2d");
    const img = ctx.createImageData(w, h);
    const d = img.data;
    const zSpan = Math.max(grid.z_max_m - grid.z_min_m, 1);

    // Sun from southwest-high for dramatic Santa Catalina canyon relief
    const sunX = -0.52, sunY = -0.48, sunZ = 0.706;

    for (let y = 0; y < h; y++) {
      const yPrev = Math.max(0, y - 1);
      const yNext = Math.min(h - 1, y + 1);
      // Note: Canvas y=0 is top, Cesium v=0 is south (y_min_m); flip vertical index so texture matches ST coords
      const gy = (h - 1) - y;
      const gyPrev = Math.max(0, gy - 1);
      const gyNext = Math.min(h - 1, gy + 1);

      for (let x = 0; x < w; x++) {
        const xPrev = Math.max(0, x - 1);
        const xNext = Math.min(w - 1, x + 1);
        const idx = gy * w + x;
        const z = zArr[idx];
        const dzdx = (zArr[gy * w + xNext] - zArr[gy * w + xPrev]) / ((xNext - xPrev) * grid.dx_m || grid.dx_m);
        const dzdy = (zArr[gyNext * w + x] - zArr[gyPrev * w + x]) / ((gyNext - gyPrev) * grid.dy_m || grid.dy_m);

        const invLen = 1 / Math.hypot(-dzdx, -dzdy, 1);
        const nx = -dzdx * invLen;
        const ny = -dzdy * invLen;
        const nz = invLen;
        const slope = 1 - nz; // 0 flat, ~0.4+ steep canyon cliff
        const shade = clamp01(nx * sunX + ny * sunY + nz * sunZ);
        const elevNorm = clamp01((z - grid.z_min_m) / zSpan);
        const contour = Math.abs((z % 50) - 25) > 23.6 ? 1 : 0;

        let r = 0, g = 0, b = 0;
        if (mode === "eo") {
          // Sonoran valley wash -> desert granite/scrub -> pine-dotted upper Santa Catalina ridges
          if (elevNorm < 0.25) {
            const t = elevNorm / 0.25;
            r = lerp(176, 152, t); g = lerp(155, 136, t); b = lerp(120, 102, t);
          } else if (elevNorm < 0.65) {
            const t = (elevNorm - 0.25) / 0.40;
            r = lerp(152, 134, t); g = lerp(136, 114, t); b = lerp(102, 92, t);
          } else {
            const t = (elevNorm - 0.65) / 0.35;
            r = lerp(134, 96, t); g = lerp(114, 110, t); b = lerp(92, 86, t);
          }
          // Steep granite cliff faces brighten toward warm canyon sandstone/granite
          const cliff = clamp01(slope * 4.5);
          r = lerp(r, 184, cliff * 0.45);
          g = lerp(g, 160, cliff * 0.40);
          b = lerp(b, 134, cliff * 0.35);
          const lit = 0.44 + 0.72 * shade;
          r *= lit; g *= lit; b *= lit;
        } else if (mode === "mwir") {
          // Illustrative 3-5 um solar-aspect heating: sunlit rocky slopes hot, shaded canyons dark
          const solarHeat = clamp01(0.22 + 0.68 * shade + 0.20 * slope - 0.14 * elevNorm);
          if (solarHeat < 0.5) {
            const t = solarHeat / 0.5;
            r = lerp(18, 175, t); g = lerp(24, 118, t); b = lerp(38, 42, t);
          } else {
            const t = (solarHeat - 0.5) / 0.5;
            r = lerp(175, 255, t); g = lerp(118, 245, t); b = lerp(42, 210, t);
          }
        } else if (mode === "lwir") {
          // Illustrative 8-14 um ironbow palette (warmer valley floor, cooler high ridge + slope modulation)
          const therm = clamp01(0.75 * (1 - elevNorm) + 0.30 * shade);
          if (therm < 0.33) {
            const t = therm / 0.33;
            r = lerp(16, 102, t); g = lerp(12, 26, t); b = lerp(46, 128, t);
          } else if (therm < 0.68) {
            const t = (therm - 0.33) / 0.35;
            r = lerp(102, 226, t); g = lerp(26, 98, t); b = lerp(128, 36, t);
          } else {
            const t = (therm - 0.68) / 0.32;
            r = lerp(226, 255, t); g = lerp(98, 248, t); b = lerp(36, 166, t);
          }
        } else {
          // Hypsometric elevation & contour relief (blue-teal -> sand -> ochre -> alpine white)
          if (elevNorm < 0.35) {
            const t = elevNorm / 0.35;
            r = lerp(26, 86, t); g = lerp(88, 164, t); b = lerp(118, 134, t);
          } else if (elevNorm < 0.72) {
            const t = (elevNorm - 0.35) / 0.37;
            r = lerp(86, 214, t); g = lerp(164, 172, t); b = lerp(134, 88, t);
          } else {
            const t = (elevNorm - 0.72) / 0.28;
            r = lerp(214, 244, t); g = lerp(172, 238, t); b = lerp(88, 230, t);
          }
          const lit = 0.62 + 0.45 * shade;
          r *= lit; g *= lit; b *= lit;
          if (contour) { r *= 0.65; g *= 0.65; b *= 0.65; }
        }

        const p = (y * w + x) * 4;
        d[p] = Math.max(0, Math.min(255, Math.round(r)));
        d[p + 1] = Math.max(0, Math.min(255, Math.round(g)));
        d[p + 2] = Math.max(0, Math.min(255, Math.round(b)));
        d[p + 3] = 255;
      }
    }
    ctx.putImageData(img, 0, 0);
    return canvas;
  }

  function drawPfd(st) {
    const w = pfdCanvas.width, h = pfdCanvas.height;
    const ctx = pfdCtx;
    ctx.clearRect(0, 0, w, h);

    // Artificial Horizon clipped in center box
    const cx = w / 2, cy = h / 2 + 6;
    const boxW = w - 84, boxH = h - 38;
    ctx.save();
    ctx.beginPath();
    ctx.rect(cx - boxW / 2, cy - boxH / 2, boxW, boxH);
    ctx.clip();

    ctx.translate(cx, cy);
    ctx.rotate((-st.bank * Math.PI) / 180);
    const pitchPx = st.pitch * 3.0;
    ctx.fillStyle = "#194a7a";
    ctx.fillRect(-w, -h + pitchPx, w * 2, h);
    ctx.fillStyle = "#5c4028";
    ctx.fillRect(-w, pitchPx, w * 2, h);
    ctx.strokeStyle = "#e8f0f6";
    ctx.lineWidth = 1.6;
    ctx.beginPath();
    ctx.moveTo(-w, pitchPx);
    ctx.lineTo(w, pitchPx);
    ctx.stroke();

    // Pitch ladder (+/- 10, +/- 20 deg)
    ctx.strokeStyle = "rgba(232,240,246,0.75)";
    ctx.lineWidth = 1;
    ctx.font = "9px monospace";
    ctx.fillStyle = "#e8f0f6";
    for (const deg of [-20, -10, 10, 20]) {
      const py = pitchPx - deg * 3.0;
      const half = Math.abs(deg) === 10 ? 20 : 12;
      ctx.beginPath();
      ctx.moveTo(-half, py);
      ctx.lineTo(half, py);
      ctx.stroke();
    }
    ctx.restore();

    // Fixed aircraft boresight symbol
    ctx.strokeStyle = "#f2c14e";
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(cx - 24, cy); ctx.lineTo(cx - 8, cy); ctx.lineTo(cx - 8, cy + 5);
    ctx.moveTo(cx + 24, cy); ctx.lineTo(cx + 8, cy); ctx.lineTo(cx + 8, cy + 5);
    ctx.stroke();
    ctx.fillStyle = "#f2c14e";
    ctx.fillRect(cx - 2, cy - 2, 4, 4);

    // Top heading tape
    ctx.fillStyle = "rgba(8,16,26,0.9)";
    ctx.fillRect(0, 0, w, 22);
    ctx.strokeStyle = "#28415a";
    ctx.strokeRect(0.5, 0.5, w - 1, 21);
    ctx.fillStyle = "#7fd3cf";
    ctx.font = "bold 11px monospace";
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillText(`HDG ${String(Math.round(st.hdg) % 360).padStart(3, "0")}°`, cx, 11);

    // Left airspeed tape
    ctx.fillStyle = "rgba(8,16,26,0.88)";
    ctx.fillRect(0, 22, 42, h - 22);
    ctx.fillStyle = "#9ab0c4";
    ctx.font = "9px monospace";
    ctx.textAlign = "center";
    ctx.fillText("SPD", 21, 36);
    ctx.fillStyle = "#58d68d";
    ctx.font = "bold 12px monospace";
    ctx.fillText(`${Math.round(st.spd)}`, 21, cy);
    ctx.fillStyle = "#9ab0c4";
    ctx.font = "9px monospace";
    ctx.fillText("m/s", 21, cy + 14);
    ctx.fillText(`${Math.round(st.spd * 1.9438)}kt`, 21, cy + 28);

    // Right altitude + AGL tape
    ctx.fillStyle = "rgba(8,16,26,0.88)";
    ctx.fillRect(w - 42, 22, 42, h - 22);
    ctx.fillStyle = "#9ab0c4";
    ctx.font = "9px monospace";
    ctx.fillText("MSL", w - 21, 36);
    ctx.fillStyle = "#7fd3cf";
    ctx.font = "bold 11px monospace";
    ctx.fillText(`${Math.round(st.z)}m`, w - 21, cy - 8);
    const agl = Math.max(0, st.z - st.g);
    ctx.fillStyle = agl < 120 ? "#f2c14e" : "#58d68d";
    ctx.font = "bold 10px monospace";
    ctx.fillText(`AGL`, w - 21, cy + 14);
    ctx.fillText(`${Math.round(agl)}m`, w - 21, cy + 27);
  }

  try {
    const resp = await fetch("sabino-terrain.json");
    if (!resp.ok) throw new Error(`HTTP ${resp.status} loading sabino-terrain.json`);
    const dataset = await resp.json();
    const grid = dataset.grid;
    const zArr = decodeDem(grid);
    const route = dataset.guided_route;

    const C = Cesium;
    const viewer = new C.Viewer("flightScene", {
      baseLayer: false, baseLayerPicker: false, geocoder: false,
      homeButton: false, sceneModePicker: false, navigationHelpButton: false,
      animation: false, timeline: false, fullscreenButton: false,
      selectionIndicator: false, infoBox: false, skyBox: false,
      requestRenderMode: true, maximumRenderTimeChange: Infinity,
    });
    const scene = viewer.scene;
    if (scene.sun) scene.sun.show = false;
    if (scene.moon) scene.moon.show = false;
    scene.globe.show = false;

    const anchor = C.Cartesian3.fromDegrees(grid.lon0, grid.lat0, 0);
    const enuToWorld = C.Transforms.eastNorthUpToFixedFrame(anchor);
    const enuAxes = C.Matrix4.getMatrix3(enuToWorld, new C.Matrix3());
    const groundUp = C.Matrix3.getColumn(enuAxes, 2, new C.Cartesian3());
    scene.light = new C.DirectionalLight({
      direction: C.Matrix3.multiplyByVector(enuAxes, new C.Cartesian3(0.52, 0.48, -0.71), new C.Cartesian3()),
      intensity: 1.45,
    });

    // Build synchronous 3DEP terrain geometry in ENU frame
    const { nx, ny } = grid;
    const positions = new Float64Array(nx * ny * 3);
    const sts = new Float32Array(nx * ny * 2);
    const indices = C.IndexDatatype.createTypedArray(nx * ny, 6 * (nx - 1) * (ny - 1));
    let ptr = 0;
    for (let y = 0; y < ny; y++) {
      for (let x = 0; x < nx; x++) {
        const v = y * nx + x;
        positions.set([grid.x_min_m + x * grid.dx_m, grid.y_min_m + y * grid.dy_m, zArr[v]], 3 * v);
        sts.set([x / (nx - 1), y / (ny - 1)], 2 * v);
        if (x < nx - 1 && y < ny - 1) {
          indices.set([v, v + 1, v + nx, v + 1, v + nx + 1, v + nx], ptr);
          ptr += 6;
        }
      }
    }
    const terrainGeom = C.GeometryPipeline.computeNormal(new C.Geometry({
      attributes: {
        position: new C.GeometryAttribute({ componentDatatype: C.ComponentDatatype.DOUBLE, componentsPerAttribute: 3, values: positions }),
        st: new C.GeometryAttribute({ componentDatatype: C.ComponentDatatype.FLOAT, componentsPerAttribute: 2, values: sts }),
      },
      indices,
      primitiveType: C.PrimitiveType.TRIANGLES,
      boundingSphere: C.BoundingSphere.fromVertices(positions),
    }));

    const surfaceCache = new Map();
    let terrainPrimitive = null;
    let activeSurface = "eo";

    function applySurface(mode) {
      activeSurface = mode;
      const meta = SURFACE_META[mode] || SURFACE_META.eo;
      if (!surfaceCache.has(mode)) {
        surfaceCache.set(mode, buildSurfaceTexture(mode, zArr, grid));
      }
      if (terrainPrimitive) scene.primitives.remove(terrainPrimitive);
      terrainPrimitive = scene.primitives.add(new C.Primitive({
        geometryInstances: new C.GeometryInstance({ geometry: terrainGeom, modelMatrix: enuToWorld }),
        appearance: new C.MaterialAppearance({
          materialSupport: C.MaterialAppearance.MaterialSupport.TEXTURED,
          material: C.Material.fromType("Image", { image: surfaceCache.get(mode) }),
          translucent: false,
        }),
        asynchronous: false,
      }));
      scene.backgroundColor = C.Color.fromCssColorString(meta.bg);
      badge.textContent = meta.label;
      badge.className = "hud-badge" + (meta.warn ? " warn" : "");
      scene.requestRender();
    }

    // Guided flight corridor ribbon polyline
    const pathPositions = route.map((s) => C.Matrix4.multiplyByPoint(enuToWorld, new C.Cartesian3(s.e, s.n, s.z), new C.Cartesian3()));
    viewer.entities.add({
      id: "canyon-corridor",
      polyline: {
        positions: pathPositions,
        width: 2.5,
        material: C.Color.fromCssColorString("#7fd3cf").withAlpha(0.65),
      },
    });

    const aircraft = viewer.entities.add({
      id: "sabino-aircraft",
      name: "Synthetic research aircraft",
      model: {
        uri: "../studio/king-farm/models/synth_light_aircraft.glb",
        scale: 2.2,
        minimumPixelSize: 42,
        shadows: C.ShadowMode.DISABLED,
      },
    });

    // Flight & UI state
    let flightMode = "guided"; // "guided" | "pilot"
    let cameraMode = "chase";  // "chase" | "cockpit" | "orbit" | "topdown"
    let playing = false;
    let cursor = 0;
    let markedState = null;
    let cur = { ...route[0] };
    let lastTs = 0;
    let rafId = 0;
    const held = new Map();

    function enuPoint(e, n, z) {
      return C.Matrix4.multiplyByPoint(enuToWorld, new C.Cartesian3(e, n, z), new C.Cartesian3());
    }

    function aircraftPose(st) {
      const pos = enuPoint(st.e, st.n, st.z);
      const hdgRad = (st.hdg * Math.PI) / 180;
      const pitchRad = (st.pitch * Math.PI) / 180;
      const rollRad = (st.bank * Math.PI) / 180;
      // Heading 0 = North (+Y in ENU), Cesium HeadingPitchRoll heading 0 = East -> subtract pi/2
      const hpr = new C.HeadingPitchRoll(hdgRad - Math.PI / 2, pitchRad, rollRad);
      const orient = C.Transforms.headingPitchRollQuaternion(pos, hpr);
      const rot = C.Matrix3.fromQuaternion(orient);
      const fwd = C.Matrix3.getColumn(rot, 0, new C.Cartesian3());
      const up = C.Matrix3.getColumn(rot, 2, new C.Cartesian3());
      return { pos, orient, fwd, up };
    }

    function updateCamera(pose, snapOrbit) {
      const { pos, fwd, up } = pose;
      scene.screenSpaceCameraController.enableInputs = cameraMode === "orbit";
      if (cameraMode === "chase") {
        viewer.camera.lookAtTransform(C.Matrix4.IDENTITY);
        const horiz = C.Cartesian3.subtract(fwd, C.Cartesian3.multiplyByScalar(groundUp, C.Cartesian3.dot(fwd, groundUp), new C.Cartesian3()), new C.Cartesian3());
        const dirH = C.Cartesian3.magnitudeSquared(horiz) > 1e-8 ? C.Cartesian3.normalize(horiz, horiz) : fwd;
        const eye = C.Cartesian3.add(
          C.Cartesian3.subtract(pos, C.Cartesian3.multiplyByScalar(dirH, 165, new C.Cartesian3()), new C.Cartesian3()),
          C.Cartesian3.multiplyByScalar(groundUp, 52, new C.Cartesian3()),
          new C.Cartesian3()
        );
        const aim = C.Cartesian3.add(pos, C.Cartesian3.multiplyByScalar(dirH, 55, new C.Cartesian3()), new C.Cartesian3());
        const direction = C.Cartesian3.normalize(C.Cartesian3.subtract(aim, eye, new C.Cartesian3()), new C.Cartesian3());
        viewer.camera.setView({ destination: eye, orientation: { direction, up: groundUp } });
      } else if (cameraMode === "cockpit") {
        viewer.camera.lookAtTransform(C.Matrix4.IDENTITY);
        const eye = C.Cartesian3.add(
          C.Cartesian3.add(pos, C.Cartesian3.multiplyByScalar(fwd, 9, new C.Cartesian3()), new C.Cartesian3()),
          C.Cartesian3.multiplyByScalar(up, 3.2, new C.Cartesian3()),
          new C.Cartesian3()
        );
        viewer.camera.setView({ destination: eye, orientation: { direction: fwd, up } });
      } else if (cameraMode === "topdown") {
        viewer.camera.lookAtTransform(C.Matrix4.IDENTITY);
        const eye = C.Cartesian3.add(pos, C.Cartesian3.multiplyByScalar(groundUp, 1750, new C.Cartesian3()), new C.Cartesian3());
        const down = C.Cartesian3.negate(groundUp, new C.Cartesian3());
        const north = C.Matrix3.getColumn(enuAxes, 1, new C.Cartesian3());
        viewer.camera.setView({ destination: eye, orientation: { direction: down, up: north } });
      } else if (cameraMode === "orbit" && snapOrbit) {
        viewer.camera.lookAt(pos, new C.HeadingPitchRange(-0.65, -0.38, 620));
        viewer.camera.lookAtTransform(C.Matrix4.IDENTITY);
      }
    }

    function renderState(snapOrbit) {
      const pose = aircraftPose(cur);
      aircraft.position = pose.pos;
      aircraft.orientation = pose.orient;
      aircraft.show = cameraMode !== "cockpit";
      updateCamera(pose, snapOrbit);
      scene.requestRender();

      const agl = Math.max(0, cur.z - cur.g);
      $("tel-spd").textContent = `${cur.spd.toFixed(1)} m/s`;
      $("tel-msl").textContent = `${cur.z.toFixed(0)} m`;
      $("tel-agl").textContent = `${agl.toFixed(0)} m`;
      $("tel-hdg").textContent = `${String(Math.round(cur.hdg) % 360).padStart(3, "0")}°`;
      $("tel-att").textContent = `${cur.bank.toFixed(1)}° / ${cur.pitch.toFixed(1)}°`;
      $("tel-gnd").textContent = `${cur.g.toFixed(0)} m`;
      $("elapsed").textContent = `${cur.t.toFixed(1)} s`;
      if (flightMode === "guided") $("seek").value = String(cursor);
      if (!pfdWrap.hidden) drawPfd(cur);
    }

    const controller = window.S3FlightGamepad ? window.S3FlightGamepad.createController() : null;
    const CAM_ORDER = ["chase", "cockpit", "orbit", "topdown"];
    const SURF_ORDER = ["eo", "mwir", "lwir", "range"];
    let lastGp = null;

    function handleGamepadButtons(gp) {
      if (!gp || !gp.connected) return;
      if (gp.pressed.options) {
        $("btn-play").click();
      }
      if (gp.pressed.share) {
        $("btn-reset").click();
      }
      if (gp.pressed.triangle) {
        const nextCam = CAM_ORDER[(CAM_ORDER.indexOf(cameraMode) + 1) % CAM_ORDER.length];
        cameraMode = nextCam;
        $("sel-camera").value = nextCam;
        renderState(true);
      }
      if (gp.pressed.circle) {
        const nextSurf = SURF_ORDER[(SURF_ORDER.indexOf(activeSurface) + 1) % SURF_ORDER.length];
        $("sel-surface").value = nextSurf;
        applySurface(nextSurf);
      }
      if (gp.pressed.square) {
        $("btn-pfd").click();
      }
      if (gp.pressed.l1) {
        $("btn-mark").click();
      }
      if (gp.pressed.r1 && !$("btn-recall").disabled) {
        $("btn-recall").click();
      }
      // Cross (x) switches directly into Manual Pilot & starts flying
      if (gp.pressed.cross) {
        if (flightMode !== "pilot") setMode("pilot");
        if (!playing) setPlaying(true);
      }
    }

    function pollGamepadState() {
      if (!controller) return null;
      const gp = controller.poll();
      lastGp = gp;
      const pill = $("gpStatus");
      if (pill) {
        pill.textContent = gp.label;
        pill.classList.toggle("connected", gp.connected);
      }
      handleGamepadButtons(gp);
      return gp;
    }

    function stepPilot(dt, gp) {
      const intents = new Set(held.values());
      const ax = (p, n) => Number(intents.has(p)) - Number(intents.has(n));
      const thrEl = $("throttle");
      let dThr = ax("faster", "slower");
      if (gp && gp.connected && dThr === 0) {
        const dpadThr = (gp.held.dpadUp ? 1 : 0) - (gp.held.dpadDown ? 1 : 0);
        if (dpadThr !== 0) dThr = dpadThr;
      }
      if (dThr !== 0) {
        thrEl.value = String(Math.max(20, Math.min(100, Number(thrEl.value) + dThr * 30 * dt)));
        $("powerOut").textContent = `${Math.round(Number(thrEl.value))}%`;
      }
      const targetSpd = 45 + (Number(thrEl.value) / 100) * 95;
      cur.spd += (targetSpd - cur.spd) * Math.min(1, dt * 1.8);

      let rollCmd = ax("right", "left");
      let pitchCmd = ax("up", "down");
      let yawCmd = ax("yawRight", "yawLeft");
      if (gp && gp.connected) {
        if (Math.abs(gp.bank) > Math.abs(rollCmd)) rollCmd = gp.bank;
        if (Math.abs(gp.pitch) > Math.abs(pitchCmd)) pitchCmd = gp.pitch;
        if (Math.abs(gp.rudder) > Math.abs(yawCmd)) yawCmd = gp.rudder;
      }
      cur.bank = Math.max(-35, Math.min(35, cur.bank + (rollCmd * 32 - cur.bank * (rollCmd === 0 ? 1.5 : 0)) * dt));
      cur.pitch = Math.max(-20, Math.min(22, cur.pitch + (pitchCmd * 22 - cur.pitch * (pitchCmd === 0 ? 1.2 : 0)) * dt));

      const turnRateDeg = (Math.tan((cur.bank * Math.PI) / 180) * 9.81 / Math.max(cur.spd, 25)) * (180 / Math.PI) + yawCmd * 18;
      cur.hdg = (cur.hdg + turnRateDeg * dt + 360) % 360;

      const hRad = (cur.hdg * Math.PI) / 180;
      const pRad = (cur.pitch * Math.PI) / 180;
      const vH = cur.spd * Math.cos(pRad);
      cur.e = Math.max(grid.x_min_m + 250, Math.min(grid.x_min_m + (nx - 1) * grid.dx_m - 250, cur.e + vH * Math.sin(hRad) * dt));
      cur.n = Math.max(grid.y_min_m + 250, Math.min(grid.y_min_m + (ny - 1) * grid.dy_m - 250, cur.n + vH * Math.cos(hRad) * dt));
      cur.z += cur.spd * Math.sin(pRad) * dt;
      cur.g = bilinearElevation(zArr, grid, cur.e, cur.n);
      if (cur.z < cur.g + 45) {
        cur.z = cur.g + 45;
        if (cur.pitch < 0) cur.pitch = 2.0;
      }
      cur.z = Math.min(cur.z, 2600);
      cur.t += dt;
    }

    function loop(ts) {
      if (!playing) return;
      const dt = lastTs ? Math.min((ts - lastTs) / 1000, 0.08) : 0.016;
      lastTs = ts;
      if (flightMode === "guided") {
        cur.t += dt;
        const idx = Math.min(route.length - 1, Math.floor(cur.t / 0.2));
        cursor = idx;
        if (idx >= route.length - 1) {
          cur = { ...route[route.length - 1] };
          setPlaying(false);
          statusLine.textContent = "Guided canyon flyby complete. Drag the timeline or switch to Manual Pilot.";
          renderState(false);
          return;
        }
        const a = route[idx], b = route[idx + 1];
        const frac = (cur.t - a.t) / Math.max(b.t - a.t, 1e-3);
        cur = {
          t: cur.t,
          e: lerp(a.e, b.e, frac),
          n: lerp(a.n, b.n, frac),
          z: lerp(a.z, b.z, frac),
          g: lerp(a.g, b.g, frac),
          spd: lerp(a.spd, b.spd, frac),
          hdg: a.hdg + (((b.hdg - a.hdg + 540) % 360) - 180) * frac,
          pitch: lerp(a.pitch, b.pitch, frac),
          bank: lerp(a.bank, b.bank, frac),
        };
      } else {
        stepPilot(dt, lastGp);
      }
      renderState(false);
      rafId = requestAnimationFrame(loop);
    }

    function setPlaying(val) {
      playing = Boolean(val);
      cancelAnimationFrame(rafId);
      lastTs = 0;
      $("btn-play").textContent = playing ? "Pause" : (flightMode === "guided" ? "Play flyby" : "Start flying");
      if (playing) rafId = requestAnimationFrame(loop);
      else held.clear();
    }

    function setMode(next) {
      flightMode = next;
      setPlaying(false);
      $("mode-guided").setAttribute("aria-pressed", String(next === "guided"));
      $("mode-pilot").setAttribute("aria-pressed", String(next === "pilot"));
      $("timelineWrap").hidden = next !== "guided";
      $("pilotPad").hidden = next !== "pilot";
      if (next === "guided") {
        cur = { ...route[cursor] };
        statusLine.textContent = "Guided 40 s Sabino Canyon flyby ready. Press Play or scrub the timeline.";
      } else {
        statusLine.textContent = "Manual Pilot ready airborne over Sabino Canyon. Press Start flying and steer with arrows/touch.";
      }
      renderState(true);
    }

    // Bind controls
    $("mode-guided").onclick = () => setMode("guided");
    $("mode-pilot").onclick = () => setMode("pilot");
    $("sel-camera").onchange = (e) => {
      cameraMode = e.target.value;
      renderState(true);
    };
    $("sel-surface").onchange = (e) => applySurface(e.target.value);
    $("btn-pfd").onclick = () => {
      pfdWrap.hidden = !pfdWrap.hidden;
      $("btn-pfd").setAttribute("aria-pressed", String(!pfdWrap.hidden));
      if (!pfdWrap.hidden) drawPfd(cur);
    };
    $("btn-play").onclick = () => {
      if (flightMode === "guided" && cursor >= route.length - 1) {
        cursor = 0;
        cur = { ...route[0] };
      }
      setPlaying(!playing);
    };
    $("btn-reset").onclick = () => {
      setPlaying(false);
      cursor = 0;
      cur = { ...route[0] };
      renderState(true);
    };
    $("btn-mark").onclick = () => {
      setPlaying(false);
      markedState = { cursor, cur: { ...cur }, cameraMode, activeSurface };
      $("btn-recall").disabled = false;
      $("btn-recall").textContent = `Recall (${cur.t.toFixed(1)} s)`;
      statusLine.textContent = `Marked viewpoint at ${cur.t.toFixed(1)} s (${cameraMode}, ${activeSurface}).`;
    };
    $("btn-recall").onclick = () => {
      if (!markedState) return;
      setPlaying(false);
      cursor = markedState.cursor;
      cur = { ...markedState.cur };
      cameraMode = markedState.cameraMode;
      $("sel-camera").value = cameraMode;
      if (activeSurface !== markedState.activeSurface) {
        $("sel-surface").value = markedState.activeSurface;
        applySurface(markedState.activeSurface);
      }
      renderState(true);
    };
    $("seek").oninput = (e) => {
      setPlaying(false);
      cursor = Number(e.target.value);
      cur = { ...route[cursor] };
      renderState(false);
    };
    $("throttle").oninput = (e) => { $("powerOut").textContent = `${e.target.value}%`; };
    if ($("invertY") && controller) {
      $("invertY").onchange = (e) => controller.setInvertPitch(e.target.checked);
    }

    // Idle & active PS4 gamepad poll so Options / Cross / Triangle work even while paused
    function idleGamepadLoop() {
      pollGamepadState();
      requestAnimationFrame(idleGamepadLoop);
    }
    requestAnimationFrame(idleGamepadLoop);

    const keyMap = {
      ArrowLeft: "left", ArrowRight: "right", ArrowUp: "up", ArrowDown: "down",
      KeyQ: "yawLeft", KeyE: "yawRight", KeyW: "faster", KeyS: "slower",
    };
    window.addEventListener("keydown", (ev) => {
      if (ev.code === "Escape" && playing) { setPlaying(false); return; }
      if (flightMode !== "pilot" || !playing || !keyMap[ev.code]) return;
      if (ev.target.closest?.("input, button, select")) return;
      ev.preventDefault();
      held.set(ev.code, keyMap[ev.code]);
    });
    window.addEventListener("keyup", (ev) => held.delete(ev.code));
    window.addEventListener("blur", () => held.clear());
    for (const btn of document.querySelectorAll("[data-intent]")) {
      btn.addEventListener("pointerdown", (ev) => {
        if (flightMode !== "pilot" || !playing) return;
        ev.preventDefault();
        held.set(ev.pointerId, btn.dataset.intent);
      });
      const rel = (ev) => held.delete(ev.pointerId);
      btn.addEventListener("pointerup", rel);
      btn.addEventListener("pointercancel", rel);
    }

    // Expose read-only inspection hook for automated browser verification
    window.sabinoFlight = {
      inspect: () => ({
        flightMode,
        cameraMode,
        activeSurface,
        pfdVisible: !pfdWrap.hidden,
        playing,
        timeS: cur.t,
        aglM: Math.max(0, cur.z - cur.g),
        bankDeg: cur.bank,
        pitchDeg: cur.pitch,
        hasMark: Boolean(markedState),
        terrainReady: Boolean(terrainPrimitive),
        gamepadConnected: Boolean(lastGp && lastGp.connected),
        gamepadIsPlayStation: Boolean(lastGp && lastGp.isPlayStation),
        gamepadLabel: lastGp ? lastGp.label : "",
      }),
      pollGamepadNow: () => pollGamepadState(),
    };

    applySurface("eo");
    $("seek").max = String(route.length - 1);
    $("btn-play").disabled = false;
    $("btn-reset").disabled = false;
    $("btn-mark").disabled = false;
    renderState(true);
    statusLine.textContent = "Sabino Canyon USGS 3DEP terrain loaded (766–1,636 m relief, 0 external requests). Press Play or choose Manual Pilot.";
  } catch (err) {
    badge.textContent = "3D Flight Studio unavailable";
    statusLine.textContent = `Could not start Sabino Canyon 3D Flight Studio: ${err.message || err}`;
  }
})();
