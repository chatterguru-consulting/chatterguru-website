"""Real desktop & mobile headless Chrome CDP verification for WEB-01 s3-workbench.html."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
import threading
from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from verify_s3_new_demos_browser import (
    ALLOWED_SABINO_EXTERNAL,
    SITE,
    _CDPSession,
    _QuietHandler,
    _find_chrome,
    _free_port,
    _set_viewport,
    _wait_for_cdp,
)


def _check_workbench(cdp: _CDPSession, origin: str, label: str, width: int, height: int, mobile: bool) -> None:
    cdp.console_errors.clear()
    cdp.page_errors.clear()
    cdp.requests.clear()
    cdp.failed_local_status.clear()
    cdp.origin = origin
    _set_viewport(cdp, width, height, mobile)

    cdp.send("Page.navigate", {"url": f"{origin}/s3-workbench.html"})
    cdp.drain(2.2)

    assert not cdp.page_errors, f"[{label}] Workbench page errors: {cdp.page_errors}"
    assert not cdp.console_errors, f"[{label}] Workbench console errors: {cdp.console_errors}"
    assert not cdp.failed_local_status, f"[{label}] Workbench failed local responses: {cdp.failed_local_status}"

    for u in cdp.requests:
        if u.startswith(("http://", "https://")) and not u.startswith(origin):
            host = urlsplit(u).hostname
            assert host in ALLOWED_SABINO_EXTERNAL, f"[{label}] Disallowed external host: {u}"

    # Four tabs, receipts, races, hostile receipts, keyboard focus and overflow
    res = cdp.eval_js(
        """(async () => {
          const out = {};
          const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
          const $ = (id) => document.getElementById(id);
          const waitFor = async (fn, ms = 4000) => { const t = Date.now(); while (Date.now() - t < ms) { if (fn()) return true; await sleep(50); } return false; };
          if ($('wb-inspector').hidden) $('wb-toggle-inspector').click();
          await sleep(100);
          out.defaultModel = $('pv-model').textContent;
          out.defaultSrc = $('wb-frame').getAttribute('src');
          out.defaultLabelledBy = $('wb-main').getAttribute('aria-labelledby');

          $('st-anywhere').click();
          await waitFor(() => $('pv-receipt').textContent.includes('sitev2-'));
          out.terrainReceipt = $('pv-receipt').textContent;
          out.terrainFrameHidden = $('wb-frame-wrap').hidden;
          out.terrainPanelShown = !$('wb-panel').hidden;
          out.terrainFrameSrc = $('wb-frame').getAttribute('src');
          out.labelledBy = $('wb-main').getAttribute('aria-labelledby');

          $('st-comms').click();
          await waitFor(() => $('pv-receipt').textContent.includes('Payload SHA-256'));
          out.commsModel = $('pv-model').textContent;
          out.commsSrc = $('wb-frame').getAttribute('src');
          out.commsReceipt = $('pv-receipt').textContent;

          // Race: a slow receipt for the terrain workspace must not overwrite the flight workspace.
          window.S3Workbench.clearReceiptCache();
          let slowCalls = 0;
          const realFetch = window.fetch;
          window.fetch = (url, opts) => new Promise((res) => (slowCalls++, setTimeout(() => res(realFetch('demos/s3/coverage/sabino-canyon/terrain-audit.json?slow=1', opts)), 700)));
          location.hash = '#anywhere/sabino-terrain';
          await sleep(50);
          $('st-flight').click();
          await sleep(1200);
          window.fetch = realFetch;
          out.raceReceipt = $('pv-receipt').textContent;
          out.raceModel = $('pv-model').textContent;
          out.slowCalls = slowCalls;

          // Hostile or malformed receipts are refused or shown as text.
          const S = window.S3Workbench.summarizeReceipt;
          out.hostile = S({ audit_digest: 'a'.repeat(64), bundle_id: '<img src=x onerror=alert(1)>', summary: {} });
          out.badHex = S({ source_commit: 'zz'.repeat(20), payload_sha256: 'a'.repeat(64) });
          out.arr = S([1, 2]);
          out.good = S({ source_commit: 'a'.repeat(40), payload_sha256: 'b'.repeat(64), source_tree_clean: true });
          out.imgs = document.querySelectorAll('#pv-receipt img, #pv-receipt script').length;

          // Keyboard: ArrowRight moves selection and focus; End jumps to SATCOM.
          $('st-flight').focus();
          $('st-flight').dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true }));
          await sleep(100);
          out.afterArrow = document.activeElement.id + ':' + $('st-anywhere').getAttribute('aria-selected');
          document.activeElement.dispatchEvent(new KeyboardEvent('keydown', { key: 'End', bubbles: true }));
          await sleep(100);
          out.afterEnd = document.activeElement.id;
          out.satcomModel = $('pv-model').textContent;
          out.satcomPresets = document.querySelectorAll('#wb-presets button').length;
          // Activating a preset keeps focus on it after the bar re-renders.
          const second = document.querySelectorAll('#wb-presets button')[1];
          second.focus(); second.click();
          await sleep(100);
          out.presetFocus = document.activeElement.dataset.preset;
          out.job = JSON.parse($('wb-job-json').textContent);
          out.laneOptions = $('wb-lane-select').options.length;

          // Switch to opt-in L1 Pyodide COMMS workspace via lane selector (must load package_manifest.json with 0 external CDN fetches)
          $('wb-lane-select').value = 'l1_pyodide';
          $('wb-lane-select').dispatchEvent(new Event('change'));
          await waitFor(() => $('pv-receipt').textContent.includes('Package SHA-256'));
          out.pyodideSrc = $('wb-frame').getAttribute('src');
          out.pyodideReceipt = $('pv-receipt').textContent;

          // Private endpoint guard must refuse arbitrary public hosts and accept tailnet / loopback
          const V = window.S3Workbench.validatePrivateEndpoint;
          out.wsRejectPublic = !V('https://evil.example.com/s3-jobs').ok;
          out.wsAcceptTailnet = V('https://box.tailnet.ts.net/s3-jobs/').ok;
          out.wsAcceptLoopback = V('http://127.0.0.1:8790').ok;

          out.scrollWidth = document.documentElement.scrollWidth;
          out.innerWidth = window.innerWidth;
          return out;
        })()"""
    )
    cdp.drain(0.6)
    assert not cdp.page_errors, f"[{label}] Page errors after tab switching: {cdp.page_errors}"
    assert res["defaultModel"] == "flight.survey_valley_preview" and res["defaultSrc"] == "demos/s3/fly/index.html", res
    assert res["defaultLabelledBy"] == "st-flight", res
    assert "sitev2-" in res["terrainReceipt"] and "not verified" in res["terrainReceipt"], f"[{label}] terrain receipt: {res}"
    assert res["terrainFrameHidden"] and res["terrainPanelShown"] and res["terrainFrameSrc"] == "about:blank", res
    assert res["labelledBy"] == "st-anywhere", res
    assert res["commsModel"] == "comms.tr38901_tdl" and res["commsSrc"].endswith("#3gpp"), f"[{label}] Comms tab failed: {res}"
    assert "Payload SHA-256" in res["commsReceipt"], f"[{label}] Comms manifest receipt did not load: {res}"
    assert res["raceModel"] == "flight.survey_valley_preview" and res["slowCalls"] == 1, res
    assert "sitev2-" not in res["raceReceipt"], f"[{label}] stale receipt overwrote the active workspace: {res}"
    assert res["hostile"] is None and res["badHex"] is None and res["arr"] is None and res["good"], res
    assert res["imgs"] == 0, res
    assert res["afterArrow"] == "st-anywhere:true" and res["afterEnd"] == "st-satcom", res
    assert res["satcomModel"] == "satcom.orbit_kinematics" and res["satcomPresets"] == 3, f"[{label}] SATCOM tab failed: {res}"
    assert res["presetFocus"] == "satcom-link", res
    assert res["job"]["schema"] == "s3-job-v1" and res["job"]["client"]["mode"] == "browser" and "limits" not in res["job"], res
    assert res["laneOptions"] == 2, f"[{label}] Expected 2 reachable lanes (L0 + opt-in L1): {res}"
    assert res["pyodideSrc"] == "demos/s3/comms-pyodide/index.html?embed=1", res
    assert "Package SHA-256" in res["pyodideReceipt"], res
    assert res["wsRejectPublic"] and res["wsAcceptTailnet"] and res["wsAcceptLoopback"], res
    # Re-verify zero external requests even after mounting opt-in Pyodide lab (no auto-download before consent!)
    for u in cdp.requests:
        if u.startswith(("http://", "https://")) and not u.startswith(origin):
            host = urlsplit(u).hostname
            assert host in ALLOWED_SABINO_EXTERNAL, f"[{label}] Disallowed external host after L1 mount: {u}"
    assert res["scrollWidth"] <= res["innerWidth"] + 1, (
        f"[{label}] Horizontal overflow: scrollWidth={res['scrollWidth']} > innerWidth={res['innerWidth']}"
    )
    print(f"PASS s3-workbench ({label} {width}x{height}): 4/4 studios, L1 opt-in zero-preload, WS guard, receipts as text, keyboard focus, overflow=0")


def main() -> int:
    chrome = _find_chrome()
    http_port = _free_port()
    cdp_port = _free_port()
    origin = f"http://127.0.0.1:{http_port}"

    handler = partial(_QuietHandler, directory=str(SITE))
    server = ThreadingHTTPServer(("127.0.0.1", http_port), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    user_dir = Path(tempfile.mkdtemp(prefix="cg-wb-cdp-"))
    proc = subprocess.Popen(
        [
            chrome,
            "--headless=new",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-background-networking",
            "--use-gl=angle",
            "--use-angle=swiftshader",
            "--enable-unsafe-swiftshader",
            f"--remote-debugging-port={cdp_port}",
            f"--user-data-dir={user_dir}",
            "about:blank",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    cdp = None
    try:
        ws_url = _wait_for_cdp(cdp_port)
        cdp = _CDPSession(ws_url)
        cdp.send("Page.enable")
        cdp.send("Runtime.enable")
        cdp.send("Network.enable")

        for label, w, h, mob in (("desktop", 1440, 900, False), ("mobile", 390, 844, True)):
            _check_workbench(cdp, origin, label, w, h, mob)
    finally:
        if cdp is not None:
            cdp.close()
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
        server.shutdown()
        server.server_close()
        shutil.rmtree(user_dir, ignore_errors=True)
    print("ALL WEB-01 WORKBENCH CHROME ACCEPTANCE CHECKS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
