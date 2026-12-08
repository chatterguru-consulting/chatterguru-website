"""Real desktop & mobile headless Chrome CDP verification for Sabino Canyon 3D Flight Studio."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
import threading
from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path

from verify_s3_new_demos_browser import (
    SITE,
    _CDPSession,
    _QuietHandler,
    _find_chrome,
    _free_port,
    _set_viewport,
    _wait_for_cdp,
)


def _check_sabino_flight(cdp: _CDPSession, origin: str, label: str, width: int, height: int, mobile: bool) -> None:
    cdp.console_errors.clear()
    cdp.page_errors.clear()
    cdp.requests.clear()
    cdp.failed_local_status.clear()
    cdp.origin = origin
    _set_viewport(cdp, width, height, mobile)

    cdp.send("Page.navigate", {"url": f"{origin}/demos/s3/fly-sabino/index.html"})
    cdp.drain(2.5)

    external = [u for u in cdp.requests if u.startswith(("http://", "https://")) and not u.startswith(origin)]
    assert not external, f"[{label}] Unexpected external requests: {external}"
    assert not cdp.page_errors, f"[{label}] Page errors: {cdp.page_errors}"
    assert not cdp.console_errors, f"[{label}] Console errors: {cdp.console_errors}"
    assert not cdp.failed_local_status, f"[{label}] Failed local responses: {cdp.failed_local_status}"

    res = cdp.eval_js(
        """(async () => {
          const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
          const $ = (id) => document.getElementById(id);
          const out = {};
          for (let i = 0; i < 200 && !window.sabinoFlight; i++) await sleep(100);  // terrain loads async
          if (!window.sabinoFlight) throw new Error('flight studio did not initialise within 20 s');
          out.hasCesiumCanvas = Boolean(document.querySelector('#flightScene canvas'));
          out.initial = window.sabinoFlight.inspect();

          // Verify Glass PFD draws real pixels
          const pfd = $('pfdCanvas');
          const d = pfd.getContext('2d').getImageData(0, 0, pfd.width, pfd.height).data;
          let pfdLit = 0;
          for (let i = 0; i < d.length; i += 4) if (d[i+3] > 0 && (d[i] > 20 || d[i+1] > 30 || d[i+2] > 40)) pfdLit++;
          out.pfdLit = pfdLit;

          // Cycle all 4 camera modes
          out.cameras = [];
          for (const cam of ['cockpit', 'orbit', 'topdown', 'chase']) {
            $('sel-camera').value = cam;
            $('sel-camera').dispatchEvent(new Event('change'));
            await sleep(80);
            out.cameras.push(window.sabinoFlight.inspect().cameraMode);
          }

          // Cycle all 4 surface views and capture MWIR disclaimer badge
          out.surfaces = [];
          for (const surf of ['mwir', 'lwir', 'range', 'eo']) {
            $('sel-surface').value = surf;
            $('sel-surface').dispatchEvent(new Event('change'));
            await sleep(100);
            if (surf === 'mwir') out.mwirBadge = $('surfaceBadge').textContent;
            out.surfaces.push(window.sabinoFlight.inspect().activeSurface);
          }

          // Scrub timeline, Mark view, reset, Recall mark
          $('seek').value = '80';
          $('seek').dispatchEvent(new Event('input'));
          await sleep(60);
          const markedTime = window.sabinoFlight.inspect().timeS;
          $('btn-mark').click();
          $('btn-reset').click();
          const resetTime = window.sabinoFlight.inspect().timeS;
          $('btn-recall').click();
          const recalledTime = window.sabinoFlight.inspect().timeS;
          out.markRecallOk = markedTime > 10 && resetTime === 0 && Math.abs(recalledTime - markedTime) < 0.01;

          // Toggle Manual Pilot mode & PFD toggle
          $('mode-pilot').click();
          out.pilotShown = !$('pilotPad').hidden;
          $('btn-pfd').click();
          out.pfdToggledOff = $('pfdWrap').hidden;

          out.scrollWidth = document.documentElement.scrollWidth;
          out.innerWidth = window.innerWidth;
          return out;
        })()"""
    )
    cdp.drain(0.3)
    assert not cdp.page_errors, f"[{label}] Page errors after interaction: {cdp.page_errors}"
    assert res["hasCesiumCanvas"] and res["initial"]["terrainReady"], f"[{label}] Terrain/Cesium failed: {res}"
    assert res["initial"]["aglM"] >= 180, f"[{label}] AGL too low: {res['initial']}"
    assert res["pfdLit"] > 1000, f"[{label}] PFD canvas blank: {res['pfdLit']}"
    assert res["cameras"] == ["cockpit", "orbit", "topdown", "chase"], res
    assert res["surfaces"] == ["mwir", "lwir", "range", "eo"], res
    assert "not calibrated radiometry" in res["mwirBadge"], res
    assert res["markRecallOk"], res
    assert res["pilotShown"] and res["pfdToggledOff"], res
    assert res["scrollWidth"] <= res["innerWidth"] + 1, (
        f"[{label}] Horizontal overflow: scrollWidth={res['scrollWidth']} > innerWidth={res['innerWidth']}"
    )
    print(f"PASS fly-sabino ({label} {width}x{height}): 4 cameras, 4 surfaces, PFD ({res['pfdLit']} px), Mark/Recall, 0 external hosts, overflow=0")


def main() -> int:
    chrome = _find_chrome()
    http_port = _free_port()
    cdp_port = _free_port()
    origin = f"http://127.0.0.1:{http_port}"

    handler = partial(_QuietHandler, directory=str(SITE))
    server = ThreadingHTTPServer(("127.0.0.1", http_port), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    user_dir = Path(tempfile.mkdtemp(prefix="cg-sabino-fly-"))
    proc = subprocess.Popen(
        [
            chrome, "--headless=new", "--no-first-run", "--no-default-browser-check",
            "--disable-background-networking", "--use-gl=angle", "--use-angle=swiftshader",
            "--enable-unsafe-swiftshader", f"--remote-debugging-port={cdp_port}",
            f"--user-data-dir={user_dir}", "about:blank",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    cdp = None
    try:
        cdp = _CDPSession(_wait_for_cdp(cdp_port))
        cdp.send("Page.enable")
        cdp.send("Runtime.enable")
        cdp.send("Network.enable")
        for label, w, h, mob in (("desktop", 1440, 900, False), ("mobile", 390, 844, True)):
            _check_sabino_flight(cdp, origin, label, w, h, mob)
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
    print("ALL SABINO CANYON 3D FLIGHT STUDIO CHROME ACCEPTANCE CHECKS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
