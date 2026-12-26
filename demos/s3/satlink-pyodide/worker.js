/* S³ satellite link lab: browser Python worker (lane L1).
 * Downloads the pinned Pyodide runtime and NumPy only after the visitor opts in, checks every
 * packaged Python file against its SHA-256, then runs satcom/link_web_reference.downlink_sweep.
 */
"use strict";

const PYODIDE_VERSION = "0.27.5";
const PYODIDE_BASE_URL = "https://cdn.jsdelivr.net/pyodide/v0.27.5/full/";

const BOOT_PY = `
import hashlib, json, sys, time

def verify_mounted_files(manifest_json):
    checked = 0
    for rel_path, expected in json.loads(manifest_json)["file_sha256"].items():
        if not rel_path.startswith("src/"):
            continue
        with open("/lab/" + rel_path, "rb") as fh:
            if hashlib.sha256(fh.read()).hexdigest() != expected:
                raise RuntimeError(f"{rel_path} does not match its published checksum")
        checked += 1
    return checked
`;

const RUN_PY = `
from sensor_scenario_studio.satcom.link_web_reference import downlink_sweep

def run_lab(params_json):
    start = time.perf_counter()
    try:
        body = {"status": "completed", "result": downlink_sweep(json.loads(params_json))}
    except ValueError as exc:
        body = {"status": "failed", "message": str(exc)}
    body["compute_ms"] = round((time.perf_counter() - start) * 1000.0, 1)
    return json.dumps(body, allow_nan=False)
`;

let pyodide = null;
let manifest = null;

const status = (message) => self.postMessage({ type: "status", message });

// The website host drops names starting with "_", so __init__.py is stored as init.py.
const servedName = (path) => path.replace(/__init__\.py$/, "init.py");

async function get(url) {
  const response = await fetch(url, { cache: "no-cache" });
  if (!response.ok) throw new Error(`Could not load ${url} (HTTP ${response.status})`);
  return response;
}

async function start() {
  if (pyodide) return;
  const t0 = performance.now();
  status("Downloading Python for your browser…");
  importScripts(`${PYODIDE_BASE_URL}pyodide.js`);
  const runtime = await loadPyodide({ indexURL: PYODIDE_BASE_URL });
  status("Downloading NumPy…");
  await runtime.loadPackage(["numpy"]);

  status("Loading and checking the satellite models…");
  const manifestText = await (await get("./pkg/package_manifest.json")).text();
  const parsed = JSON.parse(manifestText);
  for (const path of Object.keys(parsed.file_sha256)) {
    if (!path.startsWith("src/")) continue;
    const bytes = new Uint8Array(await (await get(`./pkg/${servedName(path)}`)).arrayBuffer());
    const target = `/lab/${path}`;
    runtime.FS.mkdirTree(target.slice(0, target.lastIndexOf("/")));
    runtime.FS.writeFile(target, bytes);
  }
  runtime.runPython(BOOT_PY);
  runtime.globals.set("_manifest_json", manifestText);
  // Nothing from the package is imported until every file has matched.
  const files = runtime.runPython("verify_mounted_files(_manifest_json)");
  runtime.runPython("sys.path.insert(0, '/lab/src')");
  runtime.runPython(RUN_PY);
  pyodide = runtime;
  manifest = parsed;
  self.postMessage({
    type: "ready",
    files,
    start_ms: Math.round(performance.now() - t0),
    pyodide_version: PYODIDE_VERSION,
    package_sha256: manifest.package_sha256,
    source_commit: manifest.source_commit,
  });
}

self.onmessage = async (event) => {
  const msg = event.data || {};
  try {
    if (msg.type === "init" && msg.consent === true) {
      await start();
    } else if (msg.type === "run") {
      if (!pyodide) throw new Error("Python has not started yet");
      pyodide.globals.set("_params_json", JSON.stringify(msg.params || {}));
      const body = JSON.parse(pyodide.runPython("run_lab(_params_json)"));
      self.postMessage({
        type: "result",
        id: msg.id,
        receipt: {
          schema: "s3-job-result-v1",
          model: "satcom.link_web_reference",
          model_version: `${manifest.profile}+${manifest.package_sha256.slice(0, 12)}`,
          source_commit: manifest.source_commit,
          package_sha256: manifest.package_sha256,
          mode: "browser_pyodide_l1",
          pyodide_version: PYODIDE_VERSION,
          params: msg.params || {},
          ...body,
        },
      });
    }
  } catch (err) {
    self.postMessage({ type: "error", message: err && err.message ? String(err.message) : String(err) });
  }
};
