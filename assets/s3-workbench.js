/* S³ Web Workbench Shell (WEB-01) — Unified 4-priority navigation, execution-mode selector & provenance inspector */
(function () {
  "use strict";

  const STUDIOS = {
    flight: {
      id: "flight",
      order: 1,
      title: "Flight Studio",
      summary: "60 fps browser survey flight preview; full 4-camera, glass PFD, paired EO/IR/LiDAR and offline photogrammetry remain in the desktop PySide6 Workbench.",
      presets: [
        {
          id: "survey-flight",
          label: "Survey Flight Lab (Valley)",
          src: "demos/s3/fly/index.html",
          standalone: "demos/s3/fly/index.html",
          guide: "s3-studio.html#examples",
          model: "flight.survey_valley_preview",
          modelVersion: "browser-l0-preview",
          lane: "Browser GPU (L0 Static)",
          validity: "Fictional survey valley; keyboard & touch Chase/Inspect preview (desktop Workbench adds 4 cameras, glass PFD, paired EO/MWIR/LWIR/LiDAR & offline 3D Tiles).",
          receiptUrl: null,
          extraLinks: [],
          jobContract: {
            schema: "s3-job-v1",
            model: "flight.survey_valley_preview",
            model_version: "browser-l0-preview",
            params: { scene: "synthetic_survey_valley", camera_mode: "chase", autopilot: true },
            limits: { max_seconds: 10, max_result_bytes: 2000000 },
            client: { mode: "browser_static_l0" }
          }
        }
      ]
    },
    anywhere: {
      id: "anywhere",
      order: 2,
      title: "Anywhere Scenario Studio",
      summary: "Fixed-site USGS 3DEP terrain, 3D coverage, four-face AESA scenes and recorded radar replay with verifiable site/audit receipts.",
      presets: [
        {
          id: "sabino-coverage",
          label: "Sabino Canyon 3D Coverage",
          src: "demos/s3/coverage/sabino-canyon/index.html",
          standalone: "demos/s3/coverage/sabino-canyon/index.html",
          guide: "s3-coverage-guide.html",
          model: "scenario.radar_coverage_cesium",
          modelVersion: "studio-site-v2",
          lane: "Precomputed Export (L0 Static)",
          validity: "Fixed preset site (10 m USGS 3DEP analysis / 20 m display DEM; unconverted NAVD88). Spot-checked at 6 NOAA/NGS marks (0.355 m 5-GPS-OBS RMSE; 3.506 m all-6 RMSE); does not validate grid-wide terrain or radar performance.",
          receiptUrl: "demos/s3/coverage/sabino-canyon/terrain-audit.json",
          extraLinks: [
            { label: "Terrain audit receipt", href: "demos/s3/coverage/sabino-canyon/terrain-audit.json" },
            { label: "OSM derivative GeoJSON (ODbL)", href: "demos/s3/coverage/sabino-canyon/osm-derivative.geojson", download: true }
          ],
          jobContract: {
            schema: "s3-job-v1",
            model: "scenario.radar_coverage_cesium",
            model_version: "studio-site-v2",
            params: { preset_site: "sabino_canyon_az", weather: "clear", range_step_m: 100, azimuth_step_deg: 1.0 },
            limits: { max_seconds: 90, max_result_bytes: 2000000 },
            client: { mode: "browser_static_l0" }
          }
        },
        {
          id: "south-mountain-coverage",
          label: "South Mountain 3D Coverage",
          src: "demos/s3/coverage/south-mountain/index.html",
          standalone: "demos/s3/coverage/south-mountain/index.html",
          guide: "s3-coverage-guide.html",
          model: "scenario.radar_coverage_cesium",
          modelVersion: "packaged-site-v1",
          lane: "Precomputed Export (L0 Static)",
          validity: "Generic synthetic S-band, X-band coastal & X-band AESA radars on public USGS 3DEP terrain (single-ridge diffraction; multipath off).",
          receiptUrl: null,
          extraLinks: [],
          jobContract: {
            schema: "s3-job-v1",
            model: "scenario.radar_coverage_cesium",
            model_version: "packaged-site-v1",
            params: { preset_site: "south_mountain", weather: "clear", range_step_m: 100, azimuth_step_deg: 1.0 },
            limits: { max_seconds: 90, max_result_bytes: 2000000 },
            client: { mode: "browser_static_l0" }
          }
        },
        {
          id: "king-farm-3d",
          label: "King Farm 3D Studio",
          src: "demos/s3/studio/king-farm/index.html",
          standalone: "demos/s3/studio/king-farm/index.html",
          guide: "s3-engineering-reference.html",
          model: "studio.airborne_scenario_export",
          modelVersion: "workbench-export",
          lane: "Precomputed Export (L0 Static)",
          validity: "Synthetic terrain stand-in with public USGS/NAIP imagery & OpenStreetMap buildings; display lenses are illustrative, not calibrated imagery.",
          receiptUrl: null,
          extraLinks: [],
          jobContract: {
            schema: "s3-job-v1",
            model: "studio.airborne_scenario_export",
            model_version: "workbench-export",
            params: { preset_site: "king_farm", lenses: ["visual", "ir", "radar", "tactical"] },
            limits: { max_seconds: 60, max_result_bytes: 4000000 },
            client: { mode: "browser_static_l0" }
          }
        },
        {
          id: "south-mountain-3d",
          label: "South Mountain Ridge 3D",
          src: "demos/s3/studio/south-mountain/index.html",
          standalone: "demos/s3/studio/south-mountain/index.html",
          guide: "s3-engineering-reference.html",
          model: "studio.airborne_scenario_export",
          modelVersion: "workbench-export",
          lane: "Precomputed Export (L0 Static)",
          validity: "Public USGS 3DEP ridge terrain with synthetic targets and airborne radar.",
          receiptUrl: null,
          extraLinks: [],
          jobContract: {
            schema: "s3-job-v1",
            model: "studio.airborne_scenario_export",
            model_version: "workbench-export",
            params: { preset_site: "south_mountain_i70" },
            limits: { max_seconds: 60, max_result_bytes: 4000000 },
            client: { mode: "browser_static_l0" }
          }
        },
        {
          id: "aesa-king-farm",
          label: "4-Face AESA (King Farm)",
          src: "demos/s3/aesa/king-farm-barn/index.html",
          standalone: "demos/s3/aesa/king-farm-barn/index.html",
          guide: "s3-engineering-reference.html",
          model: "swt.four_face_aesa_export",
          modelVersion: "aesa-export",
          lane: "Precomputed Export (L0 Static)",
          validity: "60 s synthetic four-face AESA search/track export with IQ cross-checks, mast thermal camera and airborne SAR chips.",
          receiptUrl: null,
          extraLinks: [],
          jobContract: {
            schema: "s3-job-v1",
            model: "swt.four_face_aesa_export",
            model_version: "aesa-export",
            params: { preset_site: "king_farm_barn", duration_s: 60 },
            limits: { max_seconds: 60, max_result_bytes: 4000000 },
            client: { mode: "browser_static_l0" }
          }
        },
        {
          id: "recorded-replay",
          label: "Recorded Radar Replay",
          src: "demos/s3/recorded-crossing/index.html",
          standalone: "demos/s3/recorded-crossing/index.html",
          guide: "s3-engineering-reference.html#assurance",
          model: "recording.retained_radar_replay",
          modelVersion: "recorded-run",
          lane: "Recorded Workbench Run (L0 Static)",
          validity: "Retained Workbench RDM, truth, observation and tracker arrays at 2.5, 7.5, 12.5 and 17.5 s.",
          receiptUrl: null,
          extraLinks: [],
          jobContract: {
            schema: "s3-job-v1",
            model: "recording.retained_radar_replay",
            model_version: "recorded-run",
            params: { bundle: "recorded-crossing", captures_s: [2.5, 7.5, 12.5, 17.5] },
            limits: { max_seconds: 30, max_result_bytes: 2000000 },
            client: { mode: "browser_static_l0" }
          }
        }
      ]
    },
    comms: {
      id: "comms",
      order: 3,
      title: "RF Communications Studio",
      summary: "Civilian 3GPP TR 38.901 large-scale path loss, LOS probability, O2I building penetration and TDL-A–E wideband frequency-selective fading.",
      presets: [
        {
          id: "tr38901-tdl",
          label: "3GPP TR 38.901 & TDL-A–E",
          src: "demos/s3/comms-satcom/index.html?embed=1#tab-3gpp",
          standalone: "demos/s3/comms-satcom/index.html#tab-3gpp",
          guide: "s3-comms-satcom-guide.html#terrestrial",
          model: "comms.tr38901_tdl",
          modelVersion: "s3-comms-satcom-export-v2",
          lane: "Precomputed Python Sweeps (L0 Static)",
          validity: "3GPP TR 38.901 RMa/UMa/UMi/InH (0.7, 3.5, 28 GHz) + TDL-A..E (30, 100, 300 ns). Civilian statistical channel models; no live Python compute in L0.",
          receiptUrl: "demos/s3/comms-satcom/manifest.json",
          extraLinks: [
            { label: "Verifiable manifest.json", href: "demos/s3/comms-satcom/manifest.json" }
          ],
          jobContract: {
            schema: "s3-job-v1",
            model: "comms.tr38901_tdl",
            model_version: "s3-comms-satcom-export-v2",
            params: { scenario: "uma", fc_ghz: 3.5, o2i: "none", profile: "TDL-C", delay_spread_ns: 300, seed: 2026 },
            limits: { max_seconds: 10, max_result_bytes: 2000000 },
            client: { mode: "browser_static_l0" }
          }
        }
      ]
    },
    satcom: {
      id: "satcom",
      order: 4,
      title: "SATCOM Studio",
      summary: "Civilian LEO/MEO/GEO pass kinematics, Doppler S-curves, ITU-R P.618/P.676/P.840 slant-path link budgets, ITU-R S.580/S.465 GSO coordination and Saleh TWTA backoff.",
      presets: [
        {
          id: "satcom-orbits",
          label: "1. Orbit Pass & Doppler",
          src: "demos/s3/comms-satcom/index.html?embed=1#tab-orbit",
          standalone: "demos/s3/comms-satcom/index.html#tab-orbit",
          guide: "s3-comms-satcom-guide.html#orbits",
          model: "satcom.orbit_kinematics",
          modelVersion: "s3-comms-satcom-export-v2",
          lane: "Precomputed Python Sweeps (L0 Static)",
          validity: "Idealized circular Keplerian passes (LEO 550/1200 km, MEO 8062 km, GEO 101° W) above 32.3° N synthetic reference terminal.",
          receiptUrl: "demos/s3/comms-satcom/manifest.json",
          extraLinks: [
            { label: "Verifiable manifest.json", href: "demos/s3/comms-satcom/manifest.json" }
          ],
          jobContract: {
            schema: "s3-job-v1",
            model: "satcom.orbit_kinematics",
            model_version: "s3-comms-satcom-export-v2",
            params: { orbit: "leo_550", inclination_deg: 53.0, min_elevation_deg: 10.0, carrier_ghz: 20.0 },
            limits: { max_seconds: 10, max_result_bytes: 2000000 },
            client: { mode: "browser_static_l0" }
          }
        },
        {
          id: "satcom-link",
          label: "2. ITU-R Link Budget",
          src: "demos/s3/comms-satcom/index.html?embed=1#tab-link",
          standalone: "demos/s3/comms-satcom/index.html#tab-link",
          guide: "s3-comms-satcom-guide.html#atmosphere",
          model: "satcom.link_budget_itur",
          modelVersion: "s3-comms-satcom-export-v2",
          lane: "Precomputed Python Sweeps (L0 Static)",
          validity: "ITU-R P.618-13 rain + P.676 gas + P.840 cloud + scintillation across S/Ku/Ka/Q-band (5°–90° elevation), transparent vs. regenerative payload.",
          receiptUrl: "demos/s3/comms-satcom/manifest.json",
          extraLinks: [
            { label: "Verifiable manifest.json", href: "demos/s3/comms-satcom/manifest.json" }
          ],
          jobContract: {
            schema: "s3-job-v1",
            model: "satcom.link_budget_itur",
            model_version: "s3-comms-satcom-export-v2",
            params: { climate: "arid_sw", band: "ka_20", exceedance_pct: 0.1 },
            limits: { max_seconds: 10, max_result_bytes: 2000000 },
            client: { mode: "browser_static_l0" }
          }
        },
        {
          id: "satcom-coord",
          label: "3. GSO Coordination & TWTA",
          src: "demos/s3/comms-satcom/index.html?embed=1#tab-coord",
          standalone: "demos/s3/comms-satcom/index.html#tab-coord",
          guide: "s3-comms-satcom-guide.html#coordination",
          model: "satcom.gso_coordination",
          modelVersion: "s3-comms-satcom-export-v2",
          lane: "Precomputed Python Sweeps (L0 Static)",
          validity: "Civilian ITU-R S.580-6 (D/λ >= 50) & S.465-6 earth-station masks + textbook Saleh TWTA IBO/OBO operating curve.",
          receiptUrl: "demos/s3/comms-satcom/manifest.json",
          extraLinks: [
            { label: "Verifiable manifest.json", href: "demos/s3/comms-satcom/manifest.json" }
          ],
          jobContract: {
            schema: "s3-job-v1",
            model: "satcom.gso_coordination",
            model_version: "s3-comms-satcom-export-v2",
            params: { mask: "S.580", dish_diameter_m: 2.4, frequency_ghz: 12.0, slot_sep_deg: 2.0 },
            limits: { max_seconds: 10, max_result_bytes: 2000000 },
            client: { mode: "browser_static_l0" }
          }
        }
      ]
    }
  };

  const state = {
    studioId: "anywhere",
    presetId: "sabino-coverage",
    inspectorOpen: true
  };

  const tabEls = Array.from(document.querySelectorAll(".wb-studio-tab"));
  const presetBar = document.getElementById("wb-presets");
  const frameEl = document.getElementById("wb-frame");
  const stageTitleEl = document.getElementById("wb-stage-title");
  const stageSummaryEl = document.getElementById("wb-stage-summary");
  const openStandaloneEl = document.getElementById("wb-open-standalone");
  const openGuideEl = document.getElementById("wb-open-guide");
  const inspectorEl = document.getElementById("wb-inspector");
  const bodyGridEl = document.getElementById("wb-body");
  const toggleInspectorBtn = document.getElementById("wb-toggle-inspector");
  const copyJobBtn = document.getElementById("wb-copy-job");
  const offlineBanner = document.getElementById("wb-offline-banner");

  const pvModel = document.getElementById("pv-model");
  const pvVersion = document.getElementById("pv-version");
  const pvLane = document.getElementById("pv-lane");
  const pvValidity = document.getElementById("pv-validity");
  const pvReceipt = document.getElementById("pv-receipt");
  const pvLinks = document.getElementById("pv-links");
  const jobJsonEl = document.getElementById("wb-job-json");

  const receiptCache = new Map();

  function updateOnlineState() {
    offlineBanner.hidden = navigator.onLine !== false;
  }
  window.addEventListener("online", updateOnlineState);
  window.addEventListener("offline", updateOnlineState);
  updateOnlineState();

  function setInspector(open) {
    state.inspectorOpen = Boolean(open);
    inspectorEl.hidden = !state.inspectorOpen;
    bodyGridEl.classList.toggle("inspector-closed", !state.inspectorOpen);
    toggleInspectorBtn.setAttribute("aria-expanded", state.inspectorOpen ? "true" : "false");
  }

  toggleInspectorBtn.addEventListener("click", () => setInspector(!state.inspectorOpen));

  async function loadReceipt(url) {
    if (!url) {
      pvReceipt.textContent = "Embedded page provenance (no separate JSON receipt)";
      return;
    }
    if (receiptCache.has(url)) {
      pvReceipt.innerHTML = receiptCache.get(url);
      return;
    }
    pvReceipt.textContent = "Loading receipt…";
    try {
      const resp = await fetch(url);
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const doc = await resp.json();
      let html = "";
      if (doc.payload_sha256 && doc.source_commit) {
        html = `Commit <code>${doc.source_commit.slice(0, 12)}</code> (clean=${Boolean(doc.source_tree_clean)}) · SHA-256 <code>${doc.payload_sha256.slice(0, 16)}…</code>`;
      } else if (doc.audit_digest && doc.bundle_id) {
        html = `Bundle <code>${doc.bundle_id}</code> · Audit <code>${doc.audit_digest.slice(0, 16)}…</code> (5-GPS RMSE ${doc.summary.five_gps_obs_marks_rmse_m} m; all-6 ${doc.summary.all_six_marks_rmse_m} m)`;
      } else {
        html = `Loaded receipt (${url})`;
      }
      receiptCache.set(url, html);
      pvReceipt.innerHTML = html;
    } catch (err) {
      pvReceipt.textContent = `Receipt unavailable offline (${err.message})`;
    }
  }

  function renderPreset(studio, preset, syncHash) {
    state.studioId = studio.id;
    state.presetId = preset.id;

    tabEls.forEach((btn) => {
      const active = btn.dataset.studio === studio.id;
      btn.setAttribute("aria-selected", active ? "true" : "false");
      btn.tabIndex = active ? 0 : -1;
    });

    presetBar.innerHTML = "";
    studio.presets.forEach((p) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "wb-preset-btn";
      btn.textContent = p.label;
      btn.dataset.preset = p.id;
      btn.setAttribute("aria-pressed", p.id === preset.id ? "true" : "false");
      btn.addEventListener("click", () => renderPreset(studio, p, true));
      presetBar.appendChild(btn);
    });

    stageTitleEl.textContent = `${studio.title} · ${preset.label}`;
    stageSummaryEl.textContent = studio.summary;
    openStandaloneEl.href = preset.standalone;
    openGuideEl.href = preset.guide;

    // Update iframe cleanly (avoid unnecessary reload if only hash changed on same base path)
    if (frameEl.getAttribute("src") !== preset.src) {
      frameEl.setAttribute("src", preset.src);
    }

    pvModel.textContent = preset.model;
    pvVersion.textContent = preset.modelVersion;
    pvLane.textContent = preset.lane;
    pvValidity.textContent = preset.validity;

    pvLinks.innerHTML = "";
    preset.extraLinks.forEach((lnk) => {
      const a = document.createElement("a");
      a.href = lnk.href;
      a.textContent = lnk.label;
      if (lnk.download) a.setAttribute("download", "");
      pvLinks.appendChild(a);
    });

    jobJsonEl.textContent = JSON.stringify(preset.jobContract, null, 2);
    loadReceipt(preset.receiptUrl);

    if (syncHash) {
      const nextHash = `#${studio.id}/${preset.id}`;
      if (window.location.hash !== nextHash) {
        history.replaceState(null, "", nextHash);
      }
    }
  }

  function selectStudio(studioId, presetId, syncHash) {
    const studio = STUDIOS[studioId] || STUDIOS.anywhere;
    const preset = studio.presets.find((p) => p.id === presetId) || studio.presets[0];
    renderPreset(studio, preset, syncHash);
  }

  tabEls.forEach((btn, idx) => {
    btn.addEventListener("click", () => selectStudio(btn.dataset.studio, null, true));
    btn.addEventListener("keydown", (ev) => {
      if (ev.key === "ArrowRight" || ev.key === "ArrowLeft") {
        ev.preventDefault();
        const nextIdx = (idx + (ev.key === "ArrowRight" ? 1 : -1) + tabEls.length) % tabEls.length;
        tabEls[nextIdx].focus();
        selectStudio(tabEls[nextIdx].dataset.studio, null, true);
      }
    });
  });

  copyJobBtn.addEventListener("click", async () => {
    const text = jobJsonEl.textContent || "";
    try {
      await navigator.clipboard.writeText(text);
      copyJobBtn.textContent = "Copied s3-job-v1 JSON";
      setTimeout(() => { copyJobBtn.textContent = "Copy s3-job-v1 JSON"; }, 1800);
    } catch {
      copyJobBtn.textContent = "Copy blocked — select JSON below";
      setTimeout(() => { copyJobBtn.textContent = "Copy s3-job-v1 JSON"; }, 2000);
    }
  });

  function applyHash() {
    const raw = (window.location.hash || "").replace(/^#/, "");
    if (!raw) {
      selectStudio(state.studioId, state.presetId, false);
      return;
    }
    const [sId, pId] = raw.split("/");
    if (STUDIOS[sId]) {
      selectStudio(sId, pId || null, false);
    } else {
      selectStudio(state.studioId, state.presetId, false);
    }
  }

  // Default collapsed inspector on narrow mobile viewports so the 3D/plot workspace gets priority
  if (window.innerWidth <= 980) {
    setInspector(false);
  }

  window.addEventListener("hashchange", applyHash);
  applyHash();
})();
