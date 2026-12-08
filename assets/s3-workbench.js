/* S³ Web Workbench Shell (WEB-01): four-priority navigation, execution-lane readout and provenance inspector.
 *
 * Public scope: civilian passive terrain, the fictional flight preview and ordinary communications examples.
 * Scenes that show radar performance over real places are not offered here while they await a separate
 * public-release review. Receipts fetched from this site are shown as plain text readouts; nothing here
 * verifies a digest, and nothing fetched is ever treated as markup.
 */
(function () {
  "use strict";

  const STUDIOS = {
    flight: {
      id: "flight",
      title: "Flight Studio",
      summary: "Browser flight previews: a fictional survey valley, and real Sabino Canyon terrain with four cameras and a glass PFD. The desktop Workbench adds paired EO/IR/LiDAR sensors and offline photogrammetry.",
      presets: [
        {
          id: "survey-flight",
          label: "Survey Flight Lab (fictional valley)",
          src: "demos/s3/fly/index.html",
          standalone: "demos/s3/fly/index.html",
          guide: "s3-studio.html#examples",
          model: "flight.survey_valley_preview",
          modelVersion: "browser preview (no versioned package)",
          lane: "Browser GPU (L0 static)",
          validity: "Fictional survey valley; keyboard and touch chase/inspect preview.",
          receiptUrl: null,
          extraLinks: [],
          example: { model: "flight.survey_valley_preview", params: { scene: "synthetic_survey_valley", camera_mode: "chase" } }
        },
        {
          id: "sabino-flight",
          label: "Sabino Canyon 3D Flight (USGS 3DEP · 4 Cameras · PFD)",
          src: "demos/s3/fly-sabino/index.html?embed=1",
          standalone: "demos/s3/fly-sabino/index.html",
          guide: "s3-studio.html#examples",
          model: "flight.sabino_canyon_terrain",
          modelVersion: "s3-flight-manifest-v1",
          lane: "Browser GPU (L0 static · 0 external requests)",
          validity: "Passive USGS 3DEP bare-earth terrain (766–1,636 m unconverted NAVD88; 0.355 m 5-GPS RMSE / 3.506 m all-6 RMSE). Illustrative EO/MWIR/LWIR/Range surface views (not calibrated radiometry); zero OSM geometry or radar performance.",
          receiptUrl: "demos/s3/fly-sabino/manifest.json",
          extraLinks: [{ label: "Flight manifest (JSON)", href: "demos/s3/fly-sabino/manifest.json" }],
          example: { model: "flight.sabino_canyon_terrain", params: { preset_site: "sabino_canyon_az", camera: "chase", surface: "eo" } }
        }
      ]
    },
    anywhere: {
      id: "anywhere",
      title: "Anywhere Scenario Studio",
      summary: "Public terrain and its provenance: where the elevation data came from, its resolution and datum, and how it was spot-checked.",
      presets: [
        {
          id: "sabino-terrain",
          label: "Sabino Canyon terrain and provenance",
          src: null,
          panel: "terrain",
          standalone: "demos/s3/coverage/sabino-canyon/terrain-audit.json",
          standaloneLabel: "Open the terrain audit ↗",
          guide: "s3-coverage-guide.html",
          model: "site.sabino_canyon_az terrain bundle",
          modelVersion: "studio-site-v2",
          lane: "Precomputed site bundle (L0 static)",
          validity: "10 m USGS 3DEP analysis grid (20 m display); heights in unconverted NAVD88. Spot-checked at six NOAA/NGS marks; this does not validate the whole grid.",
          receiptUrl: "demos/s3/coverage/sabino-canyon/terrain-audit.json",
          extraLinks: [
            { label: "Terrain audit (JSON)", href: "demos/s3/coverage/sabino-canyon/terrain-audit.json" },
            { label: "OSM derivative GeoJSON (ODbL)", href: "demos/s3/coverage/sabino-canyon/osm-derivative.geojson", download: true }
          ],
          example: { model: "site.terrain_audit", params: { preset_site: "sabino_canyon_az" } }
        }
      ]
    },
    comms: {
      id: "comms",
      title: "RF Communications Studio",
      summary: "Civilian 3GPP TR 38.901 large-scale path loss, LOS probability, O2I building penetration and TDL-A–E frequency-selective fading.",
      presets: [
        {
          id: "tr38901-tdl",
          label: "3GPP TR 38.901 & TDL (Precomputed L0)",
          src: "demos/s3/comms-satcom/index.html?embed=1#3gpp",
          standalone: "demos/s3/comms-satcom/index.html#3gpp",
          guide: "s3-comms-satcom-guide.html#terrestrial",
          model: "comms.tr38901_tdl",
          modelVersion: "s3-comms-satcom-export-v2",
          lane: "Precomputed Python sweeps (L0 static)",
          validity: "RMa/UMa/UMi/InH at 0.7, 3.5 and 28 GHz; TDL-A..E at 30, 100 and 300 ns. Statistical channel models; no live Python on this lane.",
          receiptUrl: "demos/s3/comms-satcom/manifest.json",
          extraLinks: [{ label: "Export manifest (JSON)", href: "demos/s3/comms-satcom/manifest.json" }],
          example: { model: "comms.tr38901_tdl", params: { scenario: "UMa", fc_ghz: 3.5, o2i: "none", profile: "TDL-C", delay_spread_ns: 300, speed_mps: 15, seed: 2026 } }
        },
        {
          id: "tr38901-pyodide",
          label: "Live Browser Python (L1 Pyodide)",
          src: "demos/s3/comms-pyodide/index.html?embed=1",
          standalone: "demos/s3/comms-pyodide/index.html",
          guide: "s3-comms-satcom-guide.html#terrestrial",
          model: "comms.tr38901_tdl",
          modelVersion: "civilian_comms (Pyodide 0.27.5)",
          lane: "Browser Python Web Worker (L1 opt-in)",
          validity: "Runs allow-listed tr38901_large_scale.py & tr38901_tdl.py live on your device only after explicit opt-in (~12 MB Pyodide + NumPy download; SHA-256 verified).",
          receiptUrl: "demos/s3/comms-pyodide/pkg/package_manifest.json",
          extraLinks: [{ label: "Package manifest (JSON)", href: "demos/s3/comms-pyodide/pkg/package_manifest.json" }],
          example: { model: "comms.tr38901_tdl", params: { scenario: "UMa", fc_ghz: 3.5, o2i: "none", profile: "TDL-C", delay_spread_ns: 300, speed_mps: 15, seed: 2026 } }
        }
      ]
    },
    satcom: {
      id: "satcom",
      title: "SATCOM Studio",
      summary: "Civilian LEO/MEO/GEO pass kinematics and Doppler, ITU-R P.618/P.676/P.840 link budgets, ITU-R S.580/S.465 GSO coordination masks and TWTA backoff.",
      presets: [
        {
          id: "satcom-orbits",
          label: "1. Orbit Pass & Doppler",
          src: "demos/s3/comms-satcom/index.html?embed=1#orbit",
          standalone: "demos/s3/comms-satcom/index.html#orbit",
          guide: "s3-comms-satcom-guide.html#orbits",
          model: "satcom.orbit_kinematics",
          modelVersion: "s3-comms-satcom-export-v2",
          lane: "Precomputed Python sweeps (L0 static)",
          validity: "Idealized circular Keplerian passes (LEO 550/1200 km, MEO 8062 km, GEO 101° W) over a synthetic 32.3° N reference terminal.",
          receiptUrl: "demos/s3/comms-satcom/manifest.json",
          extraLinks: [{ label: "Export manifest (JSON)", href: "demos/s3/comms-satcom/manifest.json" }],
          example: { model: "satcom.orbit_kinematics", params: { orbit: "leo_550", inclination_deg: 53.0, min_elevation_deg: 10.0, carrier_ghz: 20.0 } }
        },
        {
          id: "satcom-link",
          label: "2. ITU-R Link Budget",
          src: "demos/s3/comms-satcom/index.html?embed=1#link",
          standalone: "demos/s3/comms-satcom/index.html#link",
          guide: "s3-comms-satcom-guide.html#atmosphere",
          model: "satcom.link_budget_itur",
          modelVersion: "s3-comms-satcom-export-v2",
          lane: "Precomputed Python sweeps (L0 static)",
          validity: "ITU-R P.618-13 rain, P.676 gas, P.840 cloud and scintillation across S/Ku/Ka/Q bands (5°–90° elevation); transparent vs. regenerative payload.",
          receiptUrl: "demos/s3/comms-satcom/manifest.json",
          extraLinks: [{ label: "Export manifest (JSON)", href: "demos/s3/comms-satcom/manifest.json" }],
          example: { model: "satcom.link_budget_itur", params: { climate: "arid_sw", band: "ka_20", exceedance_pct: 0.1 } }
        },
        {
          id: "satcom-coord",
          label: "3. GSO Coordination & TWTA",
          src: "demos/s3/comms-satcom/index.html?embed=1#coord",
          standalone: "demos/s3/comms-satcom/index.html#coord",
          guide: "s3-comms-satcom-guide.html#coordination",
          model: "satcom.gso_coordination",
          modelVersion: "s3-comms-satcom-export-v2",
          lane: "Precomputed Python sweeps (L0 static)",
          validity: "ITU-R S.580-6 (D/λ ≥ 50) and S.465-6 earth-station sidelobe masks plus a textbook Saleh TWTA input/output backoff curve.",
          receiptUrl: "demos/s3/comms-satcom/manifest.json",
          extraLinks: [{ label: "Export manifest (JSON)", href: "demos/s3/comms-satcom/manifest.json" }],
          example: { model: "satcom.gso_coordination", params: { mask: "S.580", dish_diameter_m: 2.4, frequency_ghz: 12.0, slot_sep_deg: 2.0 } }
        }
      ]
    }
  };
  const ORDER = ["flight", "anywhere", "comms", "satcom"];

  const state = { studioId: "flight", presetId: "survey-flight", inspectorOpen: true };

  const $ = (id) => document.getElementById(id);
  const tabEls = ORDER.map((id) => $(`st-${id}`));
  const presetBar = $("wb-presets");
  const frameEl = $("wb-frame");
  const frameWrap = $("wb-frame-wrap");
  const panelEl = $("wb-panel");
  const panelBody = $("wb-panel-body");
  const stageEl = $("wb-main");
  const stageTitleEl = $("wb-stage-title");
  const stageSummaryEl = $("wb-stage-summary");
  const openStandaloneEl = $("wb-open-standalone");
  const openGuideEl = $("wb-open-guide");
  const inspectorEl = $("wb-inspector");
  const bodyGridEl = $("wb-body");
  const toggleInspectorBtn = $("wb-toggle-inspector");
  const copyJobBtn = $("wb-copy-job");
  const offlineBanner = $("wb-offline-banner");
  const pvModel = $("pv-model");
  const pvVersion = $("pv-version");
  const pvLane = $("pv-lane");
  const pvValidity = $("pv-validity");
  const pvReceipt = $("pv-receipt");
  const pvLinks = $("pv-links");
  const jobJsonEl = $("wb-job-json");
  const COPY_LABEL = copyJobBtn.textContent;

  // ---- Receipts: fetched JSON is validated and rendered as text only -------------------------------
  const HEX = /^[0-9a-f]+$/i;
  const SAFE_ID = /^[A-Za-z0-9_.:-]{1,96}$/;
  const receiptCache = new Map(); // url -> parsed summary (array of [label, value] pairs) or Error
  let receiptSeq = 0;

  function hexPrefix(value, min, max, keep) {
    return typeof value === "string" && value.length >= min && value.length <= max && HEX.test(value)
      ? value.slice(0, keep).toLowerCase() : null;
  }

  function finiteNumber(value) {
    return typeof value === "number" && Number.isFinite(value) ? value : null;
  }

  function summarizeReceipt(doc) {
    if (!doc || typeof doc !== "object" || Array.isArray(doc)) return null;
    const rows = [];
    const commit = hexPrefix(doc.source_commit, 7, 40, 12);
    const payload = hexPrefix(doc.payload_sha256, 64, 64, 16);
    if (commit && payload) {
      rows.push(["Source commit", commit]);
      rows.push(["Clean tree", doc.source_tree_clean === true ? "yes" : "no or not stated"]);
      rows.push(["Payload SHA-256", `${payload}…`]);
      return rows;
    }
    const pkgSha = hexPrefix(doc.package_sha256, 64, 64, 16);
    if (commit && pkgSha && typeof doc.profile === "string" && SAFE_ID.test(doc.profile)) {
      rows.push(["Profile", doc.profile]);
      rows.push(["Source commit", commit]);
      rows.push(["Clean tree", doc.source_tree_clean === true ? "yes" : "no or not stated"]);
      rows.push(["Package SHA-256", `${pkgSha}…`]);
      return rows;
    }
    const audit = hexPrefix(doc.audit_digest, 16, 128, 16);
    if (audit && typeof doc.bundle_id === "string" && SAFE_ID.test(doc.bundle_id)) {
      rows.push(["Bundle", doc.bundle_id]);
      rows.push(["Audit digest", `${audit}…`]);
      const s = doc.summary && typeof doc.summary === "object" ? doc.summary : {};
      const five = finiteNumber(s.five_gps_obs_marks_rmse_m);
      const six = finiteNumber(s.all_six_marks_rmse_m);
      if (five !== null) rows.push(["RMSE, five GPS-observed marks", `${five} m`]);
      if (six !== null) rows.push(["RMSE, all six marks", `${six} m`]);
      return rows;
    }
    return null;
  }

  function renderReceipt(url, summary) {
    pvReceipt.replaceChildren();
    const note = document.createElement("span");
    note.className = "wb-note";
    if (summary instanceof Error) {
      note.textContent = `Receipt unavailable (${summary.message}).`;
      pvReceipt.append(note);
      return;
    }
    if (!summary) {
      note.textContent = "Receipt loaded but not in a recognised format; nothing is shown from it.";
      pvReceipt.append(note);
      return;
    }
    const list = document.createElement("dl");
    list.className = "wb-receipt-kv";
    summary.forEach(([label, value]) => {
      const dt = document.createElement("dt");
      dt.textContent = label;
      const dd = document.createElement("dd");
      const code = document.createElement("code");
      code.textContent = value;
      dd.append(code);
      list.append(dt, dd);
    });
    note.textContent = `Readout of ${url.split("/").pop()} as published; not verified in your browser.`;
    pvReceipt.append(list, note);
  }

  async function loadReceipt(url) {
    const seq = ++receiptSeq;
    if (!url) {
      pvReceipt.textContent = "No separate receipt for this workspace.";
      return;
    }
    if (receiptCache.has(url)) {
      renderReceipt(url, receiptCache.get(url));
      return;
    }
    pvReceipt.textContent = "Loading receipt…";
    let summary;
    try {
      const resp = await fetch(url, { credentials: "same-origin" });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      summary = summarizeReceipt(await resp.json());
      receiptCache.set(url, summary);
    } catch (err) {
      summary = err instanceof Error ? err : new Error(String(err));
    }
    if (seq !== receiptSeq) return; // a different workspace was selected while this was loading
    renderReceipt(url, summary);
  }

  // ---- Static terrain panel (no 3D scene) --------------------------------------------------------
  function renderPanel(preset) {
    panelBody.replaceChildren();
    const p1 = document.createElement("p");
    p1.textContent = preset.validity;
    const p2 = document.createElement("p");
    p2.textContent = "The provenance inspector shows the published terrain audit. 3D site scenes that display "
      + "radar performance are not part of the public Workbench while they await a separate release review.";
    const links = document.createElement("p");
    preset.extraLinks.forEach((lnk, i) => {
      if (i) links.append(" · ");
      const a = document.createElement("a");
      a.href = lnk.href;
      a.textContent = lnk.label;
      if (lnk.download) a.setAttribute("download", "");
      links.append(a);
    });
    panelBody.append(p1, p2, links);
  }

  // ---- Online state: the banner says what really works offline ------------------------------------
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

  // ---- Rendering ----------------------------------------------------------------------------------
  function renderPreset(studio, preset, syncHash) {
    const focusedPreset = document.activeElement && document.activeElement.dataset
      ? document.activeElement.dataset.preset : undefined;
    state.studioId = studio.id;
    state.presetId = preset.id;

    tabEls.forEach((btn) => {
      const active = btn.dataset.studio === studio.id;
      btn.setAttribute("aria-selected", active ? "true" : "false");
      btn.tabIndex = active ? 0 : -1;
    });
    stageEl.setAttribute("aria-labelledby", `st-${studio.id}`);

    presetBar.replaceChildren();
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
    if (focusedPreset) {
      const again = presetBar.querySelector(`[data-preset="${focusedPreset}"]`);
      if (again) again.focus(); // keep keyboard focus on the preset that was just activated
    }

    stageTitleEl.textContent = `${studio.title} · ${preset.label}`;
    stageSummaryEl.textContent = studio.summary;
    openStandaloneEl.href = preset.standalone;
    openStandaloneEl.textContent = preset.standaloneLabel || "Open full screen ↗";
    openGuideEl.href = preset.guide;

    if (preset.src) {
      panelEl.hidden = true;
      frameWrap.hidden = false;
      if (frameEl.getAttribute("src") !== preset.src) frameEl.setAttribute("src", preset.src);
      frameEl.title = `${studio.title}: ${preset.label}`;
    } else {
      frameWrap.hidden = true;
      if (frameEl.getAttribute("src") !== "about:blank") frameEl.setAttribute("src", "about:blank");
      renderPanel(preset);
      panelEl.hidden = false;
    }

    pvModel.textContent = preset.model;
    pvVersion.textContent = preset.modelVersion;
    pvLane.textContent = preset.lane;
    pvValidity.textContent = preset.validity;

    pvLinks.replaceChildren();
    preset.extraLinks.forEach((lnk) => {
      const a = document.createElement("a");
      a.href = lnk.href;
      a.textContent = lnk.label;
      if (lnk.download) a.setAttribute("download", "");
      pvLinks.appendChild(a);
    });

    const example = { schema: "s3-job-v1", model: preset.example.model, params: preset.example.params, client: { mode: "browser" } };
    jobJsonEl.textContent = JSON.stringify(example, null, 2);
    loadReceipt(preset.receiptUrl);

    if (syncHash) {
      const nextHash = `#${studio.id}/${preset.id}`;
      if (window.location.hash !== nextHash) history.replaceState(null, "", nextHash);
    }
  }

  function selectStudio(studioId, presetId, syncHash) {
    const studio = STUDIOS[studioId] || STUDIOS.flight;
    const preset = studio.presets.find((p) => p.id === presetId) || studio.presets[0];
    renderPreset(studio, preset, syncHash);
  }

  tabEls.forEach((btn, idx) => {
    btn.addEventListener("click", () => selectStudio(btn.dataset.studio, null, true));
    btn.addEventListener("keydown", (ev) => {
      let next = null;
      if (ev.key === "ArrowRight") next = (idx + 1) % tabEls.length;
      else if (ev.key === "ArrowLeft") next = (idx - 1 + tabEls.length) % tabEls.length;
      else if (ev.key === "Home") next = 0;
      else if (ev.key === "End") next = tabEls.length - 1;
      if (next === null) return;
      ev.preventDefault();
      selectStudio(tabEls[next].dataset.studio, null, true);
      tabEls[next].focus();
    });
  });

  copyJobBtn.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(jobJsonEl.textContent || "");
      copyJobBtn.textContent = "Copied";
    } catch {
      copyJobBtn.textContent = "Copy blocked: select the JSON below";
    }
    setTimeout(() => { copyJobBtn.textContent = COPY_LABEL; }, 1800);
  });

  function applyHash() {
    const raw = (window.location.hash || "").replace(/^#/, "");
    const [sId, pId] = raw.split("/");
    if (STUDIOS[sId]) selectStudio(sId, pId || null, false);
    else selectStudio(state.studioId, state.presetId, false);
  }

  // Lane selector: switch smoothly between L0 precomputed and L1 Pyodide opt-in
  const laneSelectEl = $("wb-lane-select");
  if (laneSelectEl) {
    laneSelectEl.addEventListener("change", () => {
      if (laneSelectEl.value === "l1_pyodide") {
        selectStudio("comms", "tr38901-pyodide", true);
      } else if (state.studioId === "comms" && state.presetId === "tr38901-pyodide") {
        selectStudio("comms", "tr38901-tdl", true);
      }
    });
  }

  // Explicit opt-in connector for Private Workstation API (WEB-04 / Tailscale Serve or loopback --local-dev)
  function validatePrivateEndpoint(raw) {
    let parsed;
    try {
      parsed = new URL(String(raw || "").trim());
    } catch {
      return { ok: false, error: "Enter a valid URL (https://<host>.<tailnet>.ts.net/s3-jobs or http://127.0.0.1:8790)." };
    }
    const host = parsed.hostname.toLowerCase();
    const isLoopback = host === "127.0.0.1" || host === "localhost" || host === "::1";
    const isTailnet = parsed.protocol === "https:" && host.endsWith(".ts.net");
    if (!isLoopback && !isTailnet) {
      return { ok: false, error: "Refused: private connector accepts only https://*.ts.net or loopback http://127.0.0.1 / localhost." };
    }
    return { ok: true, base: parsed.origin + parsed.pathname.replace(/\/+$/, "") };
  }

  const wsUrlInput = $("wb-ws-url");
  const wsConnectBtn = $("wb-ws-connect");
  const wsRunBtn = $("wb-ws-run");
  const wsStatusEl = $("wb-ws-status");
  const wsResultLinkEl = $("wb-ws-result-link");
  let connectedWsBase = null;

  if (wsConnectBtn && wsUrlInput && wsStatusEl) {
    wsConnectBtn.addEventListener("click", async () => {
      const check = validatePrivateEndpoint(wsUrlInput.value);
      if (!check.ok) {
        wsStatusEl.textContent = check.error;
        connectedWsBase = null;
        if (wsRunBtn) wsRunBtn.disabled = true;
        return;
      }
      wsStatusEl.textContent = "Checking private /api/v1/models (explicit opt-in)…";
      try {
        const resp = await fetch(`${check.base}/api/v1/models`, { credentials: "include" });
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
        const info = await resp.json();
        const models = Object.keys(info.models || {});
        const sites = Object.keys(info.sites || {});
        connectedWsBase = check.base;
        wsStatusEl.textContent = `Connected (${models.length} models: ${models.join(", ")}; ${sites.length} preset sites).`;
        if (wsRunBtn) wsRunBtn.disabled = false;
      } catch (err) {
        connectedWsBase = null;
        if (wsRunBtn) wsRunBtn.disabled = true;
        wsStatusEl.textContent = `Could not reach private Workstation API (${err.message}). No automatic fallback occurred.`;
      }
    });
  }

  if (wsRunBtn && wsStatusEl) {
    wsRunBtn.addEventListener("click", async () => {
      if (!connectedWsBase) return;
      let reqObj;
      try {
        reqObj = JSON.parse(jobJsonEl.textContent || "{}");
      } catch {
        wsStatusEl.textContent = "Invalid s3-job-v1 JSON payload.";
        return;
      }
      wsStatusEl.textContent = `Submitting ${reqObj.model} job…`;
      if (wsResultLinkEl) wsResultLinkEl.hidden = true;
      try {
        const resp = await fetch(`${connectedWsBase}/api/v1/jobs`, {
          method: "POST",
          credentials: "include",
          headers: { "Content-Type": "application/json", "X-S3-Job": "1" },
          body: JSON.stringify(reqObj),
        });
        const env = await resp.json();
        if (!resp.ok) {
          wsStatusEl.textContent = `Rejected (HTTP ${resp.status}): ${(env.diagnostics || [env.error || "failed"]).join("; ")}`;
          return;
        }
        let cur = env;
        const jobId = String(cur.job_id || "");
        for (let tries = 0; tries < 90 && (cur.status === "queued" || cur.status === "running"); tries++) {
          wsStatusEl.textContent = `Job ${jobId.slice(0, 8)}… status: ${cur.status}`;
          await new Promise((r) => setTimeout(r, 1000));
          const poll = await fetch(`${connectedWsBase}/api/v1/jobs/${jobId}`, { credentials: "include" });
          if (!poll.ok) break;
          cur = await poll.json();
        }
        wsStatusEl.textContent = `Job ${jobId.slice(0, 8)}… ${cur.status} (cached=${Boolean(cur.cached)}, elapsed=${cur.elapsed_s ?? "?"} s).`;
        if (cur.status === "completed" && wsResultLinkEl && jobId) {
          wsResultLinkEl.href = `${connectedWsBase}/api/v1/jobs/${jobId}/page`;
          wsResultLinkEl.hidden = false;
        }
      } catch (err) {
        wsStatusEl.textContent = `Job submission error (${err.message}).`;
      }
    });
  }

  // Start with the inspector collapsed on narrow screens so the workspace gets the room.
  if (window.innerWidth <= 980) setInspector(false);

  window.addEventListener("hashchange", applyHash);
  applyHash();

  // Test hook (no behaviour change): lets the browser check exercise the receipt parser and endpoint guard directly.
  window.S3Workbench = Object.freeze({
    summarizeReceipt,
    validatePrivateEndpoint,
    studios: ORDER.slice(),
    clearReceiptCache: () => receiptCache.clear(),
  });
})();
