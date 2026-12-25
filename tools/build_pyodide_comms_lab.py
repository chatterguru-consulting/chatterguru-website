"""Build the WEB-02 Pyodide Browser Python COMMS Lab (Lane L1) for chatterguru-website.

Invokes chatterguru-radar-eccm-sandbox/tools/build_s3_public_package.py
(--profile civilian_comms), runs verify_package.py on the staged build, and
exports the verified civilian Python package (TR 38.901 modules plus the shared
reference workload, comms/tr38901_web_reference.py) + Web Worker +
explicit-consent UI into demos/s3/comms-pyodide/.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

PYODIDE_VERSION = "0.27.5"
PYODIDE_BASE_URL = f"https://cdn.jsdelivr.net/pyodide/v{PYODIDE_VERSION}/full/"

WORKER_JS = f"""/* S³ WEB-02 Pyodide Web Worker (Lane L1 — Browser Python)
 * Loads pinned Pyodide {PYODIDE_VERSION} + numpy ONLY after explicit user consent.
 * Mounts and SHA-256-verifies the allow-listed civilian_comms Python package from
 * same-origin ./pkg/ before executing s3-job-v1 requests.
 */
"use strict";

const PYODIDE_VERSION = "{PYODIDE_VERSION}";
const PYODIDE_BASE_URL = "{PYODIDE_BASE_URL}";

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

from eccm_sandbox.comms.tr38901_web_reference import reference_sweep

def _parse_float(raw, name, diagnostics):
    if raw is None or isinstance(raw, bool):
        diagnostics.append(f"{{name}} must be a finite number; got {{raw!r}}")
        return None
    try:
        v = float(raw)
    except (TypeError, ValueError):
        diagnostics.append(f"{{name}} must be a finite number; got {{raw!r}}")
        return None
    if not math.isfinite(v):
        diagnostics.append(f"{{name}} must be finite; got {{raw!r}}")
        return None
    return v

def _parse_int(raw, name, diagnostics):
    if raw is None or isinstance(raw, bool):
        diagnostics.append(f"{{name}} must be an integer; got {{raw!r}}")
        return None
    try:
        v = int(raw)
    except (TypeError, ValueError):
        diagnostics.append(f"{{name}} must be an integer; got {{raw!r}}")
        return None
    return v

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
            raise RuntimeError(f"SHA-256 mismatch for {{rel_path}}: expected {{exp_hash}}, got {{actual}}")
        checked += 1
    return checked

def run_comms_job(params_json):
    t0 = time.perf_counter()
    p = json.loads(params_json)
    diagnostics = []
    scen_key = str(p.get("scenario", "UMa"))
    fc_ghz = _parse_float(p.get("fc_ghz", 3.5), "fc_ghz", diagnostics)
    o2i_key = str(p.get("o2i", "none"))
    tdl_key = str(p.get("profile", "TDL-C"))
    ds_ns = _parse_float(p.get("delay_spread_ns", 300.0), "delay_spread_ns", diagnostics)
    speed_mps = _parse_float(p.get("speed_mps", 15.0), "speed_mps", diagnostics)
    seed = _parse_int(p.get("seed", 2026), "seed", diagnostics)

    if scen_key not in ("RMa", "UMa", "UMi", "InH"):
        diagnostics.append(f"scenario must be one of RMa, UMa, UMi, InH; got {{scen_key!r}}")
    if fc_ghz is not None and not (0.5 <= fc_ghz <= 100.0):
        diagnostics.append(f"fc_ghz must be in [0.5, 100.0]; got {{fc_ghz}}")
    if scen_key == "RMa" and fc_ghz is not None and fc_ghz > 30.0:
        diagnostics.append(f"3GPP TR 38.901 RMa is defined up to 30 GHz; got {{fc_ghz}} GHz")
    if o2i_key not in ("none", "low_loss", "high_loss"):
        diagnostics.append(f"o2i must be none, low_loss or high_loss; got {{o2i_key!r}}")
    if tdl_key not in ("TDL-A", "TDL-B", "TDL-C", "TDL-D", "TDL-E"):
        diagnostics.append(f"profile must be TDL-A..TDL-E; got {{tdl_key!r}}")
    if ds_ns is not None and not (10.0 <= ds_ns <= 1000.0):
        diagnostics.append(f"delay_spread_ns must be in [10, 1000]; got {{ds_ns}}")
    if speed_mps is not None and not (0.5 <= speed_mps <= 120.0):
        diagnostics.append(f"speed_mps must be in [0.5, 120]; got {{speed_mps}}")
    if seed is not None and not (0 <= seed <= 10_000_000):
        diagnostics.append(f"seed must be in [0, 10000000]; got {{seed}}")
    if diagnostics:
        return json.dumps({{"status": "failed", "diagnostics": diagnostics, "result": None, "compute_ms": 0.0}})

    # The one WEB-09 reference workload: the same function the job API and Streamlit lab run.
    result = reference_sweep(scen_key, fc_ghz, o2i_key, tdl_key, ds_ns, speed_mps, seed)

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    return json.dumps({{
        "status": "completed",
        "diagnostics": [],
        "compute_ms": elapsed_ms,
        "result": result,
    }}, allow_nan=False)
`;

async function sha256Hex(text) {{
  const data = new TextEncoder().encode(text);
  const hash = await crypto.subtle.digest("SHA-256", data);
  return Array.from(new Uint8Array(hash)).map((b) => b.toString(16).padStart(2, "0")).join("");
}}

async function initPyodide() {{
  if (pyodide) return;
  const t0 = performance.now();
  self.postMessage({{ type: "status", stage: "loading_runtime", message: `Downloading pinned Pyodide v${{PYODIDE_VERSION}} runtime…` }});
  importScripts(`${{PYODIDE_BASE_URL}}pyodide.js`);
  pyodide = await loadPyodide({{ indexURL: PYODIDE_BASE_URL }});

  self.postMessage({{ type: "status", stage: "loading_numpy", message: "Loading NumPy WebAssembly wheel…" }});
  await pyodide.loadPackage(["numpy"]);

  self.postMessage({{ type: "status", stage: "mounting_pkg", message: "Fetching & SHA-256 verifying allow-listed civilian_comms Python files…" }});
  const mfResp = await fetch("./pkg/package_manifest.json");
  if (!mfResp.ok) throw new Error(`Failed to fetch package_manifest.json (HTTP ${{mfResp.status}})`);
  const mfText = await mfResp.text();
  pkgManifest = JSON.parse(mfText);

  pyodide.FS.mkdirTree("/src/eccm_sandbox/comms");
  for (const relPath of Object.keys(pkgManifest.file_sha256)) {{
    if (!relPath.startsWith("src/")) continue;
    // The website host drops names starting with "_", so __init__.py is stored as init.py.
    const subPath = relPath.slice(4).replace(/__init__\\.py$/, "init.py");
    const r = await fetch(`./pkg/${{subPath}}`);
    if (!r.ok) throw new Error(`Failed to fetch ${{subPath}} (HTTP ${{r.status}})`);
    const bytes = new Uint8Array(await r.arrayBuffer());
    pyodide.FS.writeFile("/" + relPath, bytes);
  }}
  pyodide.runPython("import sys\\nif '/src' not in sys.path: sys.path.insert(0, '/src')");
  pyodide.runPython(RUNNER_PY);
  pyodide.globals.set("_mf_json", mfText);
  const verifiedFiles = pyodide.runPython("verify_mounted_files(_mf_json)");
  coldStartMs = Math.round(performance.now() - t0);
  const memMb = (self.performance && self.performance.memory)
    ? +(self.performance.memory.usedJSHeapSize / (1024 * 1024)).toFixed(1)
    : null;

  self.postMessage({{
    type: "ready",
    pyodide_version: PYODIDE_VERSION,
    cold_start_ms: coldStartMs,
    verified_files: verifiedFiles,
    package_sha256: pkgManifest.package_sha256,
    source_commit: pkgManifest.source_commit,
    js_heap_mb: memMb,
  }});
}}

self.onmessage = async (ev) => {{
  const msg = ev.data || {{}};
  try {{
    if (msg.type === "init") {{
      if (!msg.consent) {{
        self.postMessage({{ type: "error", message: "Explicit user consent is required before downloading Pyodide." }});
        return;
      }}
      await initPyodide();
      return;
    }}
    if (msg.type === "run") {{
      if (!pyodide || !pkgManifest) {{
        self.postMessage({{ type: "error", message: "Pyodide worker is not initialized yet." }});
        return;
      }}
      const req = msg.request || {{}};
      const model = req.model || "comms.tr38901_tdl";
      const modelVersion = `civilian_comms+${{pkgManifest.package_sha256.slice(0, 12)}}`;
      const canonicalKey = JSON.stringify({{ schema: "s3-job-v1", model, model_version: modelVersion, params: req.params || {{}} }});
      const paramsDigest = await sha256Hex(canonicalKey);

      if (resultCache.has(paramsDigest)) {{
        const cached = resultCache.get(paramsDigest);
        self.postMessage({{
          type: "result",
          envelope: {{
            ...cached,
            cached: true,
            elapsed_s: 0.001,
          }},
        }});
        return;
      }}

      const t0 = performance.now();
      pyodide.globals.set("_params_json", JSON.stringify(req.params || {{}}));
      const rawOut = pyodide.runPython("run_comms_job(_params_json)");
      const out = JSON.parse(rawOut);
      const elapsedS = +((performance.now() - t0) / 1000.0).toFixed(4);
      const memMb = (self.performance && self.performance.memory)
        ? +(self.performance.memory.usedJSHeapSize / (1024 * 1024)).toFixed(1)
        : null;

      const envelope = {{
        schema: "s3-job-result-v1",
        job_id: paramsDigest.slice(0, 32),
        request: {{
          schema: "s3-job-v1",
          model,
          model_version: modelVersion,
          params: req.params || {{}},
          limits: req.limits || {{ max_seconds: 10, max_result_bytes: 2000000 }},
          client: {{ mode: "browser_pyodide_l1" }},
        }},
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
      }};
      if (out.status === "completed") {{
        if (resultCache.size >= 32) {{
          resultCache.delete(resultCache.keys().next().value);
        }}
        resultCache.set(paramsDigest, envelope);
      }}
      self.postMessage({{ type: "result", envelope }});
    }}
  }} catch (err) {{
    self.postMessage({{
      type: "error",
      message: err && err.message ? String(err.message) : String(err),
    }});
  }}
}};
"""

HTML_TEMPLATE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>3GPP TR 38.901 Live Browser Python Lab (WEB-02) | Chatterguru S³</title>
<meta name="description" content="Opt-in live browser Python execution (Pyodide Web Worker, Lane L1) running the canonical allow-listed S³ civilian 3GPP TR 38.901 and TDL-A–E modules on your device.">
<style>
:root {
  --bg: #0b1420;
  --panel: #101d2e;
  --card: #142438;
  --line: #274059;
  --text: #e8f0f6;
  --muted: #9ab0c4;
  --accent: #7fd3cf;
  --warn: #f2c14e;
  --danger: #f07167;
  --ok: #58d68d;
  --purple: #b39ddb;
}
* { box-sizing: border-box; }
html, body {
  margin: 0;
  min-height: 100%;
  background: var(--bg);
  color: var(--text);
  font: 14px/1.5 system-ui, -apple-system, "Segoe UI", sans-serif;
  overflow-x: hidden;
}
a { color: var(--accent); text-decoration: none; }
a:hover { text-decoration: underline; }
header.topbar {
  position: sticky;
  top: 0;
  z-index: 10;
  display: flex;
  flex-wrap: wrap;
  gap: 10px 16px;
  align-items: center;
  padding: 10px 16px;
  background: rgba(11, 20, 32, 0.95);
  border-bottom: 1px solid var(--line);
}
header.topbar h1 { font-size: 16px; margin: 0; flex: 1; min-width: 190px; }
body.embed-mode header.topbar { display: none; }
main { max-width: 1240px; margin: 0 auto; padding: 14px 16px; }
.consent-box {
  background: var(--panel);
  border: 1px solid rgba(127, 211, 207, 0.45);
  border-radius: 10px;
  padding: 14px 16px;
  margin-bottom: 14px;
}
.consent-box h2 { margin: 0 0 6px; font-size: 15px; color: var(--accent); }
.consent-box p { margin: 6px 0; color: var(--muted); font-size: 13px; }
.consent-box code { color: var(--text); font-size: 12px; word-break: break-all; }
.btn-row { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; margin-top: 10px; }
button.btn {
  font: inherit;
  font-weight: 600;
  padding: 8px 14px;
  border-radius: 7px;
  border: 1px solid #355473;
  background: #172b42;
  color: var(--text);
  cursor: pointer;
  min-height: 38px;
}
button.btn.primary { background: var(--accent); color: #062026; border-color: var(--accent); }
button.btn:disabled { opacity: 0.55; cursor: not-allowed; }
button.btn:focus-visible, select:focus-visible, input:focus-visible { outline: 2px solid var(--warn); outline-offset: 2px; }
.status-bar {
  padding: 9px 12px;
  border-radius: 8px;
  background: var(--card);
  border: 1px solid var(--line);
  margin-bottom: 14px;
  font-size: 13px;
  color: var(--muted);
}
.status-bar.ok { border-color: rgba(88, 214, 141, 0.5); color: var(--ok); }
.status-bar.err { border-color: rgba(240, 113, 103, 0.6); color: var(--danger); }
.controls {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(175px, 1fr));
  gap: 10px 12px;
  padding: 12px 14px;
  background: var(--panel);
  border: 1px solid var(--line);
  border-radius: 10px;
  margin-bottom: 14px;
}
.control { display: flex; flex-direction: column; gap: 4px; }
.control label { font-size: 11px; text-transform: uppercase; letter-spacing: 0.05em; color: var(--muted); }
.control select, .control input {
  font: inherit;
  color: var(--text);
  background: #172b42;
  border: 1px solid #355473;
  border-radius: 6px;
  padding: 6px 9px;
  min-height: 34px;
  max-width: 100%;
}
.kpis {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(160px, 1fr));
  gap: 10px;
  margin-bottom: 14px;
}
.kpi { background: var(--card); border: 1px solid var(--line); border-radius: 8px; padding: 9px 11px; }
.kpi .k { font-size: 11px; text-transform: uppercase; letter-spacing: 0.04em; color: var(--muted); }
.kpi .v { font-size: 18px; font-weight: 700; font-variant-numeric: tabular-nums; margin-top: 2px; }
.kpi .s { font-size: 12px; color: var(--muted); }
.charts { display: grid; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); gap: 14px; }
.chart-card {
  background: var(--panel);
  border: 1px solid var(--line);
  border-radius: 10px;
  padding: 12px 14px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.chart-card h3 { margin: 0; font-size: 14px; }
.chart-legend { display: flex; flex-wrap: wrap; gap: 10px 14px; font-size: 11px; color: var(--muted); }
.chart-legend span { display: inline-flex; align-items: center; gap: 5px; }
.chart-legend i { display: inline-block; width: 14px; height: 2px; border-radius: 1px; }
.chart-legend i.dashed { border-top: 2px dashed currentColor; height: 0; background: none !important; }
.canvas-wrap { position: relative; width: 100%; height: 270px; }
.canvas-wrap canvas { width: 100%; height: 100%; display: block; border-radius: 6px; background: #09111b; }
footer.prov {
  margin-top: 16px;
  padding: 10px 14px;
  background: var(--panel);
  border: 1px solid var(--line);
  border-radius: 10px;
  font-size: 12px;
  color: var(--muted);
}
footer.prov code { color: var(--text); word-break: break-all; }
@media (max-width: 640px) {
  main { padding: 10px; }
  .charts { grid-template-columns: 1fr; }
  .canvas-wrap { height: 220px; }
}
</style>
</head>
<body>
<header class="topbar">
  <a href="../../../s3-workbench.html#comms/tr38901-pyodide">← S³ Web Workbench</a>
  <h1>3GPP TR 38.901 &amp; TDL Live Browser Python Lab (Lane L1)</h1>
  <a href="../comms-satcom/index.html#3gpp">Precomputed L0 fallback</a>
</header>

<main>
  <section class="consent-box" id="consent-box">
    <h2>Opt-in Live Browser Python Execution (Pyodide v__PYODIDE_VERSION__ Web Worker)</h2>
    <p>
      Nothing external is downloaded until you click <strong>Enable Live Browser Python</strong> below.
      Enabling downloads the pinned Pyodide v__PYODIDE_VERSION__ WebAssembly runtime + NumPy (~12 MB from jsDelivr CDN)
      into a background Web Worker on your device and runs the exact allow-listed civilian Python modules
      (<code>tr38901_large_scale.py</code>, <code>tr38901_tdl.py</code> and the shared reference workload <code>tr38901_web_reference.py</code>, SHA-256 verified before execution).
      No visitor inputs leave your browser.
    </p>
    <p>
      Package: <code>civilian_comms</code> · Source commit: <code>__SOURCE_COMMIT__</code> ·
      Package SHA-256: <code>__PACKAGE_SHA256__</code> · <a href="pkg/package_manifest.json">package_manifest.json</a>
    </p>
    <div class="btn-row">
      <button class="btn primary" id="btn-enable" type="button">Enable Live Browser Python (~12 MB opt-in)</button>
      <a class="btn" href="../comms-satcom/index.html#3gpp" style="display:inline-flex;align-items:center;">Use Zero-Download Precomputed Explorer (L0)</a>
    </div>
  </section>

  <div class="status-bar" id="status-bar" role="status">
    Idle (Lane L1 not started — zero external network requests made). Click <strong>Enable Live Browser Python</strong> to boot the Web Worker.
  </div>

  <section class="controls" aria-label="Live 3GPP TR 38.901 and TDL parameters">
    <div class="control">
      <label for="in-scen">TR 38.901 Scenario</label>
      <select id="in-scen">
        <option value="RMa">RMa · Rural Macro</option>
        <option value="UMa" selected>UMa · Urban Macro</option>
        <option value="UMi">UMi · Street Canyon</option>
        <option value="InH">InH · Indoor Office</option>
      </select>
    </div>
    <div class="control">
      <label for="in-fc">Carrier Freq (GHz, 0.5–100)</label>
      <input id="in-fc" type="number" min="0.5" max="100" step="0.1" value="3.5">
    </div>
    <div class="control">
      <label for="in-o2i">O2I Wall Penetration</label>
      <select id="in-o2i">
        <option value="none" selected>Outdoor only (0 dB)</option>
        <option value="low_loss">Low-loss building (10 m)</option>
        <option value="high_loss">High-loss IRR glass (10 m)</option>
      </select>
    </div>
    <div class="control">
      <label for="in-tdl">TDL Profile</label>
      <select id="in-tdl">
        <option value="TDL-A">TDL-A (NLOS)</option>
        <option value="TDL-B">TDL-B (NLOS)</option>
        <option value="TDL-C" selected>TDL-C (NLOS)</option>
        <option value="TDL-D">TDL-D (LOS Rician)</option>
        <option value="TDL-E">TDL-E (LOS Strong Rician)</option>
      </select>
    </div>
    <div class="control">
      <label for="in-ds">RMS Delay Spread (ns, 10–1000)</label>
      <input id="in-ds" type="number" min="10" max="1000" step="10" value="300">
    </div>
    <div class="control">
      <label for="in-speed">Speed (m/s, 0.5–120)</label>
      <input id="in-speed" type="number" min="0.5" max="120" step="0.5" value="15">
    </div>
    <div class="control">
      <label for="in-seed">PRNG Seed</label>
      <input id="in-seed" type="number" min="0" max="10000000" step="1" value="2026">
    </div>
    <div class="control" style="justify-content:flex-end;">
      <button class="btn primary" id="btn-run" type="button" disabled>Run Live in Python</button>
    </div>
  </section>

  <div class="btn-row" style="margin-bottom:14px;">
    <button class="btn" id="btn-bench" type="button" disabled>Run WEB-09 Reference Benchmark (UMa 3.5 GHz / TDL-C 300 ns)</button>
    <button class="btn" id="btn-dl" type="button" disabled>Download s3-job-result-v1 Receipt (JSON)</button>
  </div>

  <section class="kpis" id="kpis">
    <div class="kpi"><div class="k">Lane &amp; Runtime</div><div class="v">L1 · Standby</div><div class="s">Pyodide v__PYODIDE_VERSION__ opt-in</div></div>
    <div class="kpi"><div class="k">Cold / Job Time</div><div class="v">—</div><div class="s">Measured in Web Worker</div></div>
    <div class="kpi"><div class="k">Breakpoint &amp; O2I</div><div class="v">—</div><div class="s">Explicit null on InH</div></div>
    <div class="kpi"><div class="k">TDL K-Factor</div><div class="v">—</div><div class="s">Explicit null on NLOS</div></div>
  </section>

  <section class="charts">
    <article class="chart-card">
      <h3>3GPP TR 38.901 LOS/NLOS Path Loss &amp; P(LOS)</h3>
      <div class="chart-legend" aria-label="Path loss chart legend">
        <span><i style="background:#f07167"></i>NLOS Path Loss (dB)</span>
        <span><i style="background:#7fd3cf"></i>LOS Path Loss (dB)</span>
        <span><i class="dashed" style="color:#f2c14e"></i>P(LOS) right axis (0–1)</span>
      </div>
      <div class="canvas-wrap"><canvas id="cv-pl"></canvas></div>
    </article>
    <article class="chart-card">
      <h3>TDL Frequency-Selective Transfer Function |H(f)|</h3>
      <div class="chart-legend" aria-label="TDL transfer function legend">
        <span><i style="background:#7fd3cf"></i>Realization 1 (dB)</span>
        <span><i style="background:#f2c14e"></i>Realization 2 (dB)</span>
        <span><i class="dashed" style="color:#b39ddb"></i>Realization 3 (dB)</span>
      </div>
      <div class="canvas-wrap"><canvas id="cv-tdl"></canvas></div>
    </article>
  </section>

  <footer class="prov">
    <strong>WEB-02 Lane L1 Provenance:</strong> Runs canonical allow-listed <code>civilian_comms</code> Python modules
    from commit <code>__SOURCE_COMMIT__</code> (package SHA-256 <code>__PACKAGE_SHA256__</code>) inside a non-blocking Web Worker.
    Unclassified civilian synthetic models only.
  </footer>
</main>

<script>
(function () {
  "use strict";
  if (new URLSearchParams(window.location.search).get("embed") === "1") {
    document.body.classList.add("embed-mode");
  }

  const btnEnable = document.getElementById("btn-enable");
  const btnRun = document.getElementById("btn-run");
  const btnBench = document.getElementById("btn-bench");
  const btnDl = document.getElementById("btn-dl");
  const statusBar = document.getElementById("status-bar");
  const kpisEl = document.getElementById("kpis");

  let worker = null;
  let workerReady = false;
  let lastEnvelope = null;

  function setStatus(text, cls) {
    statusBar.textContent = text;
    statusBar.className = "status-bar" + (cls ? " " + cls : "");
  }

  function currentParams() {
    return {
      scenario: document.getElementById("in-scen").value,
      fc_ghz: parseFloat(document.getElementById("in-fc").value),
      o2i: document.getElementById("in-o2i").value,
      profile: document.getElementById("in-tdl").value,
      delay_spread_ns: parseFloat(document.getElementById("in-ds").value),
      speed_mps: parseFloat(document.getElementById("in-speed").value),
      seed: parseInt(document.getElementById("in-seed").value, 10),
    };
  }

  function drawLines(canvas, x, series, opts) {
    const rect = canvas.getBoundingClientRect();
    if (rect.width < 10 || rect.height < 10) return;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const w = Math.round(rect.width), h = Math.round(rect.height);
    canvas.width = w * dpr; canvas.height = h * dpr;
    const ctx = canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);

    const pad = { l: 50, r: opts.y2 ? 46 : 16, t: 14, b: 32 };
    const pw = w - pad.l - pad.r, ph = h - pad.t - pad.b;
    const logX = Boolean(opts.logX);
    const xMin = logX ? Math.log10(Math.min(...x)) : Math.min(...x);
    const xMax = logX ? Math.log10(Math.max(...x)) : Math.max(...x);
    const mapX = (v) => pad.l + ((logX ? Math.log10(v) : v) - xMin) / Math.max(xMax - xMin, 1e-9) * pw;

    const pSeries = series.filter((s) => !s.y2);
    const sSeries = series.filter((s) => s.y2);
    const getBounds = (arr, fMin, fMax) => {
      let lo = Infinity, hi = -Infinity;
      arr.forEach((s) => s.y.forEach((v) => { if (Number.isFinite(v)) { lo = Math.min(lo, v); hi = Math.max(hi, v); } }));
      if (fMin !== undefined) lo = fMin;
      if (fMax !== undefined) hi = fMax;
      if (!Number.isFinite(lo) || hi <= lo) { lo = 0; hi = 1; }
      return [lo, hi];
    };
    const [y1Min, y1Max] = getBounds(pSeries, opts.y1Min, opts.y1Max);
    const mapY1 = (v) => pad.t + ph - ((v - y1Min) / Math.max(y1Max - y1Min, 1e-9)) * ph;
    const mapY2 = (v) => pad.t + ph - ((v - 0) / 1.0) * ph;

    ctx.strokeStyle = "rgba(154,176,196,0.16)";
    ctx.fillStyle = "#9ab0c4";
    ctx.font = "11px system-ui, sans-serif";
    for (let i = 0; i <= 4; i++) {
      const f = i / 4;
      const yy = pad.t + ph - f * ph;
      ctx.beginPath(); ctx.moveTo(pad.l, yy); ctx.lineTo(pad.l + pw, yy); ctx.stroke();
      ctx.textAlign = "right"; ctx.textBaseline = "middle";
      ctx.fillText((y1Min + f * (y1Max - y1Min)).toFixed(0), pad.l - 6, yy);
      if (sSeries.length) {
        ctx.textAlign = "left";
        ctx.fillText(f.toFixed(2), pad.l + pw + 6, yy);
      }
    }
    ctx.textAlign = "center"; ctx.textBaseline = "bottom";
    ctx.fillText(opts.xLabel || "", pad.l + pw / 2, h - 3);

    series.forEach((s) => {
      const my = s.y2 ? mapY2 : mapY1;
      ctx.save();
      ctx.strokeStyle = s.color;
      ctx.lineWidth = s.width || 2;
      if (s.dashed) ctx.setLineDash([5, 4]);
      ctx.beginPath();
      s.y.forEach((v, i) => {
        const px = mapX(x[i]), py = my(v);
        if (i === 0) ctx.moveTo(px, py); else ctx.lineTo(px, py);
      });
      ctx.stroke();
      ctx.restore();
    });
  }

  function renderResult(env) {
    lastEnvelope = env;
    btnDl.disabled = false;
    if (env.status !== "completed") {
      setStatus("Parameter diagnostic (fail-closed): " + (env.diagnostics || []).join("; "), "err");
      return;
    }
    const r = env.result;
    const bpStr = r.breakpoint_m !== null ? `${r.breakpoint_m.toFixed(0)} m` : "null (N/A)";
    const kStr = r.tdl.k_factor_db !== null ? `${r.tdl.k_factor_db.toFixed(1)} dB` : "null (NLOS)";
    const heapStr = env.js_heap_mb !== null ? ` · Heap ${env.js_heap_mb} MB` : "";
    kpisEl.innerHTML = [
      { k: "Lane & Runtime", v: `L1 · Pyodide ${env.pyodide_version}`, s: `Verified SHA-256 ${env.package_sha256.slice(0, 12)}…` },
      { k: "Cold / Job Time", v: `${env.cold_start_ms} ms / ${env.cached ? "cached" : env.compute_ms + " ms"}`, s: `Elapsed ${(env.elapsed_s * 1000).toFixed(1)} ms${heapStr}` },
      { k: "Breakpoint & O2I", v: bpStr, s: `O2I +${r.o2i_loss_db.toFixed(1)} dB · σ_SF ${r.sf_los_db}/${r.sf_nlos_db} dB` },
      { k: "TDL Profile", v: `${r.tdl.n_taps} taps · K=${kStr}`, s: `${r.tdl.fading_type} · B_coh ${(1000 / (5 * r.tdl.rms_ds_ns)).toFixed(2)} MHz` },
    ].map((item) => `<div class="kpi"><div class="k">${item.k}</div><div class="v">${item.v}</div><div class="s">${item.s}</div></div>`).join("");

    drawLines(document.getElementById("cv-pl"), r.d2d_m, [
      { y: r.pl_nlos_db, color: "#f07167", width: 2.3 },
      { y: r.pl_los_db, color: "#7fd3cf", width: 2.3 },
      { y: r.p_los, color: "#f2c14e", y2: true, dashed: true, width: 1.8 },
    ], { logX: true, y2: true, xLabel: "2D Ground Distance (m, log scale)" });

    drawLines(document.getElementById("cv-tdl"), r.tdl.freq_mhz, [
      { y: r.tdl.h_mag_db[0], color: "#7fd3cf", width: 2.0 },
      { y: r.tdl.h_mag_db[1], color: "#f2c14e", width: 1.5 },
      { y: r.tdl.h_mag_db[2], color: "#b39ddb", width: 1.3, dashed: true },
    ], { y1Min: -30, y1Max: 10, xLabel: "Frequency Offset (MHz)" });

    setStatus(
      `Completed live in Browser Python (L1) — compute ${env.compute_ms} ms, cached=${env.cached}, digest=${env.params_digest.slice(0, 12)}…`,
      "ok"
    );
  }

  function submitJob(params) {
    if (!worker || !workerReady) return;
    setStatus("Running canonical Python inside Web Worker…", "");
    worker.postMessage({
      type: "run",
      request: {
        schema: "s3-job-v1",
        model: "comms.tr38901_tdl",
        params,
        limits: { max_seconds: 10, max_result_bytes: 2000000 },
        client: { mode: "browser_pyodide_l1" },
      },
    });
  }

  btnEnable.addEventListener("click", () => {
    if (typeof Worker === "undefined") {
      setStatus("This browser does not support Web Workers; use the zero-download precomputed L0 explorer instead.", "err");
      return;
    }
    btnEnable.disabled = true;
    setStatus("Starting Web Worker and downloading pinned Pyodide runtime…", "");
    worker = new Worker("worker.js");
    worker.onerror = (e) => {
      setStatus(`Worker startup failed (${e.message || "offline or blocked CDN"}). Use the precomputed L0 explorer instead.`, "err");
      btnEnable.disabled = false;
    };
    worker.onmessage = (ev) => {
      const m = ev.data || {};
      if (m.type === "status") {
        setStatus(m.message, "");
      } else if (m.type === "ready") {
        workerReady = true;
        btnRun.disabled = false;
        btnBench.disabled = false;
        setStatus(
          `Pyodide v${m.pyodide_version} ready in ${m.cold_start_ms} ms (${m.verified_files} Python files SHA-256 verified). Running initial model…`,
          "ok"
        );
        submitJob(currentParams());
      } else if (m.type === "result") {
        renderResult(m.envelope);
      } else if (m.type === "error") {
        setStatus(`Browser Python error: ${m.message}. Precomputed L0 explorer remains available.`, "err");
        btnEnable.disabled = false;
      }
    };
    worker.postMessage({ type: "init", consent: true });
  });

  btnRun.addEventListener("click", () => submitJob(currentParams()));
  btnBench.addEventListener("click", () => {
    document.getElementById("in-scen").value = "UMa";
    document.getElementById("in-fc").value = "3.5";
    document.getElementById("in-o2i").value = "none";
    document.getElementById("in-tdl").value = "TDL-C";
    document.getElementById("in-ds").value = "300";
    document.getElementById("in-speed").value = "15";
    document.getElementById("in-seed").value = "2026";
    submitJob(currentParams());
  });
  btnDl.addEventListener("click", () => {
    if (!lastEnvelope) return;
    const blob = new Blob([JSON.stringify(lastEnvelope, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `s3_pyodide_receipt_${lastEnvelope.params_digest.slice(0, 12)}.json`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  });
  window.addEventListener("resize", () => { if (lastEnvelope && lastEnvelope.status === "completed") renderResult(lastEnvelope); });
})();
</script>
</body>
</html>
"""


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--radar-repo",
        type=Path,
        default=Path(__file__).resolve().parents[2] / "chatterguru-radar-eccm-sandbox",
    )
    ap.add_argument(
        "--out-dir",
        type=Path,
        default=Path(__file__).resolve().parents[1] / "demos" / "s3" / "comms-pyodide",
    )
    args = ap.parse_args()

    builder = args.radar_repo / "tools" / "build_s3_public_package.py"
    if not builder.is_file():
        raise FileNotFoundError(f"Missing WEB-00 builder: {builder}")

    tmp_root = Path(tempfile.mkdtemp(prefix="s3-web02-pkg-"))
    pkg_stage = tmp_root / "civilian_comms"
    try:
        subprocess.run(
            [sys.executable, str(builder), "--profile", "civilian_comms", "--out", str(pkg_stage)],
            check=True,
        )
        subprocess.run(
            [sys.executable, str(pkg_stage / "verify_package.py")],
            check=True,
        )
        manifest_path = pkg_stage / "package_manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if not manifest.get("source_tree_clean"):
            raise RuntimeError("Refusing to export WEB-02 package from a dirty radar checkout")

        pkg_dest = args.out_dir / "pkg"
        if pkg_dest.exists():
            shutil.rmtree(pkg_dest)
        pkg_dest.mkdir(parents=True, exist_ok=True)
        shutil.copy2(manifest_path, pkg_dest / "package_manifest.json")
        shutil.copytree(pkg_stage / "src" / "eccm_sandbox", pkg_dest / "eccm_sandbox")
        for init in list(pkg_dest.rglob("__init__.py")):
            init.rename(init.with_name("init.py"))  # GitHub Pages does not publish names starting with "_"

        worker_path = args.out_dir / "worker.js"
        worker_path.write_text(WORKER_JS, encoding="utf-8", newline="\n")

        html = (
            HTML_TEMPLATE
            .replace("__PYODIDE_VERSION__", PYODIDE_VERSION)
            .replace("__SOURCE_COMMIT__", manifest["source_commit"])
            .replace("__PACKAGE_SHA256__", manifest["package_sha256"])
        )
        index_path = args.out_dir / "index.html"
        index_path.write_text(html, encoding="utf-8", newline="\n")

        html_sha = hashlib.sha256(index_path.read_bytes()).hexdigest()
        print(
            f"built WEB-02 Pyodide lab -> {args.out_dir} "
            f"(pyodide={PYODIDE_VERSION}, commit={manifest['source_commit'][:12]}, "
            f"package_sha256={manifest['package_sha256'][:16]}, html_sha256={html_sha[:16]})"
        )
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
