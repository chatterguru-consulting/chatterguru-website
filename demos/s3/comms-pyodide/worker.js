/* S³ WEB-02 Pyodide Web Worker (Lane L1 — Browser Python)
 * Loads pinned Pyodide 0.27.5 + numpy ONLY after explicit user consent.
 * Mounts and SHA-256-verifies the allow-listed civilian_comms Python package from
 * same-origin ./pkg/ before executing s3-job-v1 requests.
 */
"use strict";

const PYODIDE_VERSION = "0.27.5";
const PYODIDE_BASE_URL = "https://cdn.jsdelivr.net/pyodide/v0.27.5/full/";

let pyodide = null;
let pkgManifest = null;
let coldStartMs = null;
const resultCache = new Map();

const RUNNER_PY = `
import hashlib
import json
import math
import time
import numpy as np

from eccm_sandbox.comms.tr38901_large_scale import (
    O2IBuildingModel,
    Tr38901Scenario,
    los_probability,
    o2i_building_loss_db,
    path_loss_db,
)
from eccm_sandbox.comms.tr38901_tdl import (
    TdlProfile,
    max_doppler_hz,
    tdl_frequency_response,
    tdl_power_delay_profile,
    tdl_tap_gains,
)

def _r(val, ndigits=3):
    v = float(val)
    if not math.isfinite(v):
        raise ValueError(f"Non-finite value: {v!r}")
    return round(v, ndigits)

def verify_mounted_files(manifest_json):
    manifest = json.loads(manifest_json)
    expected = manifest["file_sha256"]
    checked = 0
    for rel_path, exp_hash in expected.items():
        if not rel_path.startswith("src/"):
            continue
        local = "/" + rel_path
        with open(local, "rb") as fh:
            actual = hashlib.sha256(fh.read()).hexdigest()
        if actual != exp_hash:
            raise RuntimeError(f"SHA-256 mismatch for {rel_path}: expected {exp_hash}, got {actual}")
        checked += 1
    return checked

def run_comms_job(params_json):
    t0 = time.perf_counter()
    p = json.loads(params_json)
    scen_key = str(p.get("scenario", "UMa"))
    fc_ghz = float(p.get("fc_ghz", 3.5))
    o2i_key = str(p.get("o2i", "none"))
    tdl_key = str(p.get("profile", "TDL-C"))
    ds_ns = float(p.get("delay_spread_ns", 300.0))
    speed_mps = float(p.get("speed_mps", 15.0))
    seed = int(p.get("seed", 2026))

    diagnostics = []
    if scen_key not in ("RMa", "UMa", "UMi", "InH"):
        diagnostics.append(f"scenario must be one of RMa, UMa, UMi, InH; got {scen_key!r}")
    if not (0.5 <= fc_ghz <= 100.0):
        diagnostics.append(f"fc_ghz must be in [0.5, 100.0]; got {fc_ghz}")
    if scen_key == "RMa" and fc_ghz > 30.0:
        diagnostics.append(f"3GPP TR 38.901 RMa is defined up to 30 GHz; got {fc_ghz} GHz")
    if o2i_key not in ("none", "low_loss", "high_loss"):
        diagnostics.append(f"o2i must be none, low_loss or high_loss; got {o2i_key!r}")
    if tdl_key not in ("TDL-A", "TDL-B", "TDL-C", "TDL-D", "TDL-E"):
        diagnostics.append(f"profile must be TDL-A..TDL-E; got {tdl_key!r}")
    if not (10.0 <= ds_ns <= 1000.0):
        diagnostics.append(f"delay_spread_ns must be in [10, 1000]; got {ds_ns}")
    if not (0.5 <= speed_mps <= 120.0):
        diagnostics.append(f"speed_mps must be in [0.5, 120]; got {speed_mps}")
    if not (0 <= seed <= 10_000_000):
        diagnostics.append(f"seed must be in [0, 10000000]; got {seed}")
    if diagnostics:
        return json.dumps({"status": "failed", "diagnostics": diagnostics, "result": None, "compute_ms": 0.0})

    scen_map = {
        "RMa": (Tr38901Scenario.RMA, 10.0, 5000.0),
        "UMa": (Tr38901Scenario.UMA, 10.0, 5000.0),
        "UMi": (Tr38901Scenario.UMI_STREET_CANYON, 10.0, 2000.0),
        "InH": (Tr38901Scenario.INH_OFFICE, 2.0, 148.0),
    }
    scen_enum, dmin, dmax = scen_map[scen_key]
    fc_hz = fc_ghz * 1e9
    dists = np.geomspace(dmin, dmax, 60)

    if o2i_key == "none":
        o2i_loss, o2i_sf = 0.0, 0.0
    elif o2i_key == "low_loss":
        o2i_loss, o2i_sf = o2i_building_loss_db(O2IBuildingModel.LOW_LOSS, fc_hz, 10.0)
    else:
        o2i_loss, o2i_sf = o2i_building_loss_db(O2IBuildingModel.HIGH_LOSS, fc_hz, 10.0)

    pl_los, pl_nlos, p_los = [], [], []
    bp_m = None
    sf_los, sf_nlos = 0.0, 0.0
    for d in dists:
        rl = path_loss_db(scen_enum, fc_hz, float(d), los=True)
        rn = path_loss_db(scen_enum, fc_hz, float(d), los=False)
        pl_los.append(_r(rl.path_loss_db + o2i_loss, 2))
        pl_nlos.append(_r(rn.path_loss_db + o2i_loss, 2))
        p_los.append(_r(los_probability(scen_enum, float(d)), 4))
        bp_m = _r(rl.breakpoint_distance_m, 1) if (rl.breakpoint_distance_m is not None and math.isfinite(rl.breakpoint_distance_m)) else None
        sf_los = _r(rl.shadow_fading_std_db, 2)
        sf_nlos = _r(rn.shadow_fading_std_db, 2)

    pdp = tdl_power_delay_profile(TdlProfile(tdl_key), ds_ns * 1e-9)
    rng = np.random.default_rng(seed)
    fd_hz = max_doppler_hz(speed_mps, fc_hz)
    gains = tdl_tap_gains(rng, pdp, fd_hz, np.array([0.0]), n_realizations=3)
    freqs_mhz = np.linspace(-20.0, 20.0, 161)
    h_mat = np.reshape(tdl_frequency_response(pdp, gains, freqs_mhz * 1e6), (3, len(freqs_mhz)))
    h_db = [[_r(20.0 * math.log10(max(abs(v), 1e-6)), 2) for v in h_mat[i]] for i in range(3)]
    is_rician = any(float(k) > 0.0 for k in pdp.k_factors)
    k_factor_db = (
        _r(pdp.model_k_factor_db, 2)
        if is_rician and pdp.model_k_factor_db is not None and math.isfinite(pdp.model_k_factor_db)
        else None
    )

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    return json.dumps({
        "status": "completed",
        "diagnostics": [],
        "compute_ms": elapsed_ms,
        "result": {
            "d2d_m": [_r(float(d), 2) for d in dists],
            "pl_los_db": pl_los,
            "pl_nlos_db": pl_nlos,
            "p_los": p_los,
            "breakpoint_m": bp_m,
            "o2i_loss_db": _r(o2i_loss, 2),
            "o2i_sf_db": _r(o2i_sf, 2),
            "sf_los_db": sf_los,
            "sf_nlos_db": sf_nlos,
            "tdl": {
                "profile": tdl_key,
                "n_taps": int(pdp.n_taps),
                "fading_type": "rician_los" if is_rician else "rayleigh_nlos",
                "k_factor_db": k_factor_db,
                "rms_ds_ns": _r(pdp.rms_delay_spread_s * 1e9, 2),
                "mean_delay_ns": _r(pdp.mean_delay_s * 1e9, 2),
                "max_doppler_hz": _r(fd_hz, 2),
                "freq_mhz": [_r(float(f), 2) for f in freqs_mhz],
                "h_mag_db": h_db,
            },
        },
    }, allow_nan=False)
`;

async function sha256Hex(text) {
  const data = new TextEncoder().encode(text);
  const hash = await crypto.subtle.digest("SHA-256", data);
  return Array.from(new Uint8Array(hash)).map((b) => b.toString(16).padStart(2, "0")).join("");
}

async function initPyodide() {
  if (pyodide) return;
  const t0 = performance.now();
  self.postMessage({ type: "status", stage: "loading_runtime", message: `Downloading pinned Pyodide v${PYODIDE_VERSION} runtime…` });
  importScripts(`${PYODIDE_BASE_URL}pyodide.js`);
  pyodide = await loadPyodide({ indexURL: PYODIDE_BASE_URL });

  self.postMessage({ type: "status", stage: "loading_numpy", message: "Loading NumPy WebAssembly wheel…" });
  await pyodide.loadPackage(["numpy"]);

  self.postMessage({ type: "status", stage: "mounting_pkg", message: "Fetching & SHA-256 verifying allow-listed civilian_comms Python files…" });
  const mfResp = await fetch("./pkg/package_manifest.json");
  if (!mfResp.ok) throw new Error(`Failed to fetch package_manifest.json (HTTP ${mfResp.status})`);
  const mfText = await mfResp.text();
  pkgManifest = JSON.parse(mfText);

  pyodide.FS.mkdirTree("/src/eccm_sandbox/comms");
  for (const relPath of Object.keys(pkgManifest.file_sha256)) {
    if (!relPath.startsWith("src/")) continue;
    const subPath = relPath.slice(4); // eccm_sandbox/...
    const r = await fetch(`./pkg/${subPath}`);
    if (!r.ok) throw new Error(`Failed to fetch ${subPath} (HTTP ${r.status})`);
    const bytes = new Uint8Array(await r.arrayBuffer());
    pyodide.FS.writeFile("/" + relPath, bytes);
  }
  pyodide.runPython("import sys\nif '/src' not in sys.path: sys.path.insert(0, '/src')");
  pyodide.runPython(RUNNER_PY);
  pyodide.globals.set("_mf_json", mfText);
  const verifiedFiles = pyodide.runPython("verify_mounted_files(_mf_json)");
  coldStartMs = Math.round(performance.now() - t0);
  const memMb = (self.performance && self.performance.memory)
    ? +(self.performance.memory.usedJSHeapSize / (1024 * 1024)).toFixed(1)
    : null;

  self.postMessage({
    type: "ready",
    pyodide_version: PYODIDE_VERSION,
    cold_start_ms: coldStartMs,
    verified_files: verifiedFiles,
    package_sha256: pkgManifest.package_sha256,
    source_commit: pkgManifest.source_commit,
    js_heap_mb: memMb,
  });
}

self.onmessage = async (ev) => {
  const msg = ev.data || {};
  try {
    if (msg.type === "init") {
      if (!msg.consent) {
        self.postMessage({ type: "error", message: "Explicit user consent is required before downloading Pyodide." });
        return;
      }
      await initPyodide();
      return;
    }
    if (msg.type === "run") {
      if (!pyodide || !pkgManifest) {
        self.postMessage({ type: "error", message: "Pyodide worker is not initialized yet." });
        return;
      }
      const req = msg.request || {};
      const model = req.model || "comms.tr38901_tdl";
      const modelVersion = `civilian_comms+${pkgManifest.package_sha256.slice(0, 12)}`;
      const canonicalKey = JSON.stringify({ schema: "s3-job-v1", model, model_version: modelVersion, params: req.params || {} });
      const paramsDigest = await sha256Hex(canonicalKey);

      if (resultCache.has(paramsDigest)) {
        const cached = resultCache.get(paramsDigest);
        self.postMessage({
          type: "result",
          envelope: {
            ...cached,
            cached: true,
            elapsed_s: 0.001,
          },
        });
        return;
      }

      const t0 = performance.now();
      pyodide.globals.set("_params_json", JSON.stringify(req.params || {}));
      const rawOut = pyodide.runPython("run_comms_job(_params_json)");
      const out = JSON.parse(rawOut);
      const elapsedS = +((performance.now() - t0) / 1000.0).toFixed(4);
      const memMb = (self.performance && self.performance.memory)
        ? +(self.performance.memory.usedJSHeapSize / (1024 * 1024)).toFixed(1)
        : null;

      const envelope = {
        schema: "s3-job-result-v1",
        job_id: paramsDigest.slice(0, 32),
        request: {
          schema: "s3-job-v1",
          model,
          model_version: modelVersion,
          params: req.params || {},
          limits: req.limits || { max_seconds: 10, max_result_bytes: 2000000 },
          client: { mode: "browser_pyodide_l1" },
        },
        model,
        model_version: modelVersion,
        params_digest: paramsDigest,
        status: out.status,
        cached: false,
        elapsed_s: elapsedS,
        compute_ms: out.compute_ms,
        cold_start_ms: coldStartMs,
        js_heap_mb: memMb,
        mode: "browser_pyodide_l1",
        pyodide_version: PYODIDE_VERSION,
        source_commit: pkgManifest.source_commit,
        package_sha256: pkgManifest.package_sha256,
        diagnostics: out.diagnostics || [],
        result: out.result,
      };
      if (out.status === "completed") {
        if (resultCache.size >= 32) {
          resultCache.delete(resultCache.keys().next().value);
        }
        resultCache.set(paramsDigest, envelope);
      }
      self.postMessage({ type: "result", envelope });
    }
  } catch (err) {
    self.postMessage({
      type: "error",
      message: err && err.message ? String(err.message) : String(err),
    });
  }
};
