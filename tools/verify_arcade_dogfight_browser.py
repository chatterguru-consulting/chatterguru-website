"""Real desktop & mobile headless Chrome CDP acceptance test for 1v1 Arcade Dogfight & homepage."""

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


def _check_dogfight(cdp: _CDPSession, origin: str, label: str, width: int, height: int, mobile: bool) -> None:
    cdp.console_errors.clear()
    cdp.page_errors.clear()
    cdp.requests.clear()
    cdp.failed_local_status.clear()
    cdp.origin = origin
    _set_viewport(cdp, width, height, mobile)

    cdp.send("Page.navigate", {"url": f"{origin}/demos/s3/arcade-dogfight/index.html"})
    cdp.drain(1.4)

    assert not cdp.page_errors, f"[{label}] Dogfight page errors: {cdp.page_errors}"
    assert not cdp.console_errors, f"[{label}] Dogfight console errors: {cdp.console_errors}"
    assert not cdp.failed_local_status, f"[{label}] Dogfight failed local responses: {cdp.failed_local_status}"
    ext = [u for u in cdp.requests if u.startswith(("http://", "https://")) and not u.startswith(origin)]
    assert not ext, f"[{label}] Unexpected external requests in Arcade Dogfight: {ext}"

    res = cdp.eval_js(
        """(async () => {
          const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
          const t0 = Date.now();
          while (!window.S3ArcadeDogfight && Date.now() - t0 < 5000) await sleep(50);
          const api = window.S3ArcadeDogfight;
          if (!api) return { error: 'Missing S3ArcadeDogfight hook' };

          // 1. Verify initial state & non-blank 3D canvas
          const cv = document.getElementById('ad-canvas');
          const px = cv.getContext('2d').getImageData(0, 0, Math.min(cv.width, 64), Math.min(cv.height, 64)).data;
          let nonZero = 0;
          for (let i = 0; i < px.length; i += 4) { if (px[i] + px[i+1] + px[i+2] > 0) nonZero++; }

          // 2. Duel mode: start, launch tag, verify shot in flight, raise shield, step to resolution
          api.reset(true);
          api.fireTag(0);
          api.stepSim(0.1);
          const midShot = api.getState();
          api.raiseShield(0);
          api.stepSim(0.1);
          const shielded = api.getState();
          for (let i = 0; i < 20; i++) api.stepSim(0.05);
          const afterShot = api.getState();

          // 3. Switch to North-Up Arena Map and back to 3D Chase
          api.setView('map');
          const mapView = api.getState().view;
          api.setView('chase');

          // 4. Air Rally mode: step aircraft north through Gate 1 (north=300 m) and confirm score
          api.setMode('rally-ai');
          api.start();
          for (let i = 0; i < 180; i++) api.stepSim(0.05); // 9 s at ~45 m/s > 300 m
          const rallyState = api.getState();

          // 5. Mock Gamepad API (PlayStation DS4 ID, generic Wireless Controller, standard gamepad) + rejected playEffect Promise
          let unhandledRejections = 0;
          window.addEventListener('unhandledrejection', () => { unhandledRejections++; });

          const classify = window.S3FlightGamepad.classifyController;
          const famDs4 = classify('Wireless Controller (STANDARD GAMEPAD Vendor: 054c Product: 09cc)').family;
          const famPsGeneric = classify('Wireless Controller').family;
          const famStd = classify('Xbox Wireless Controller').family;

          api.setMode('duel-ai');
          api.reset(false);
          const mkBtns = (activeIdx, r2Val = 0) => Array.from({ length: 16 }, (_, i) => ({
            pressed: activeIdx.includes(i),
            value: i === 7 ? r2Val : (activeIdx.includes(i) ? 1 : 0),
          }));
          // Include a vibrationActuator whose playEffect returns a REJECTING Promise
          let mockPad = {
            id: 'Wireless Controller (STANDARD GAMEPAD Vendor: 054c Product: 09cc)',
            mapping: 'standard',
            connected: true,
            axes: [0, 0, 0, 0],
            buttons: mkBtns([]),
            vibrationActuator: { playEffect: () => Promise.reject(new Error('haptics blocked')) },
          };
          navigator.getGamepads = () => [mockPad];
          api.pollGamepadNow(0.05);
          const ps4Connected = api.getState();

          // Trigger rumble on rejecting Promise AND missing actuator -> must produce zero unhandled rejections
          api.triggerRumble(60);
          mockPad = { ...mockPad, vibrationActuator: undefined };
          api.triggerRumble(60);
          mockPad = { ...mockPad, vibrationActuator: { playEffect: () => Promise.reject(new Error('blocked again')) } };
          await sleep(50);

          // Press Options (9) to start match
          mockPad = { ...mockPad, buttons: mkBtns([9]) };
          api.pollGamepadNow(0.05);
          const ps4Started = api.getState().playing;

          // Hold Left Stick right+up, R2 throttle, and press Cross (0) to launch tag
          mockPad = { ...mockPad, axes: [0.85, -0.65, 0, 0], buttons: mkBtns([0], 0.9) };
          for (let i = 0; i < 6; i++) api.stepSim(0.05);
          const ps4Flight = api.getState();

          // Press Circle (1) for Shield and Square (2) for Arena Map toggle
          mockPad = { ...mockPad, axes: [0, 0, 0, 0], buttons: mkBtns([1, 2]) };
          api.stepSim(0.05);
          const ps4Actions = api.getState();
          navigator.getGamepads = () => [];
          await sleep(50);

          // 6. Accessibility: focused native button + Space does NOT hijack pause/resume, and repeated Space does NOT toggle
          api.reset(true); // playing = true
          const resetBtn = document.getElementById('ad-reset');
          resetBtn.focus();
          resetBtn.dispatchEvent(new KeyboardEvent('keydown', { code: 'Space', key: ' ', bubbles: true, cancelable: true }));
          const playingAfterFocusedBtnSpace = api.getState().playing;
          resetBtn.blur();
          document.body.dispatchEvent(new KeyboardEvent('keydown', { code: 'Space', key: ' ', repeat: true, bubbles: true, cancelable: true }));
          const playingAfterRepeatSpace = api.getState().playing;
          document.body.dispatchEvent(new KeyboardEvent('keydown', { code: 'Space', key: ' ', repeat: false, bubbles: true, cancelable: true }));
          const playingAfterBodySpace = api.getState().playing;

          return {
            nonZero,
            midShot,
            shielded,
            afterShot,
            mapView,
            rallyState,
            famDs4,
            famPsGeneric,
            famStd,
            unhandledRejections,
            ps4Connected,
            ps4Started,
            ps4Flight,
            ps4Actions,
            playingAfterFocusedBtnSpace,
            playingAfterRepeatSpace,
            playingAfterBodySpace,
            scrollWidth: document.documentElement.scrollWidth,
            innerWidth: window.innerWidth,
          };
        })()"""
    )
    assert "error" not in res, f"[{label}] {res}"
    assert res["nonZero"] > 200, f"[{label}] Blank canvas: {res['nonZero']}"
    assert res["midShot"]["shotsCount"] == 1, f"[{label}] Tag did not launch: {res['midShot']}"
    assert res["shielded"]["shieldActive"][0] is True, f"[{label}] Shield did not activate: {res['shielded']}"
    assert res["afterShot"]["shotsCount"] == 0, f"[{label}] Tag did not resolve after 1.0 s: {res['afterShot']}"
    assert res["mapView"] == "map", res
    assert len(res["rallyState"]["gateScores"][0]) >= 1 and res["rallyState"]["points"][0] > 0, (
        f"[{label}] Air Rally Gate 1 did not score: {res['rallyState']}"
    )
    assert res["famDs4"] == "playstation_ds4_id", res
    assert res["famPsGeneric"] == "playstation_family", res
    assert res["famStd"] == "standard_gamepad", res
    assert res["unhandledRejections"] == 0, f"[{label}] Unhandled rejection from playEffect: {res}"
    assert res["ps4Connected"]["gamepadConnected"] and res["ps4Connected"]["gamepadFamily"] == "playstation_ds4_id", res["ps4Connected"]
    assert res["ps4Started"] is True, "Options button did not start match"
    assert res["ps4Flight"]["pilotBankDeg"] > 10.0 and res["ps4Flight"]["pilotPitchDeg"] > 4.0, res["ps4Flight"]
    assert res["ps4Flight"]["throttle"] > 55 and res["ps4Flight"]["shotsCount"] == 1, res["ps4Flight"]
    assert res["ps4Actions"]["shieldActive"][0] is True and res["ps4Actions"]["view"] == "map", res["ps4Actions"]
    assert res["playingAfterFocusedBtnSpace"] is True, "Focused button Space must not hijack pause"
    assert res["playingAfterRepeatSpace"] is True, "Repeated Space must not toggle pause"
    assert res["playingAfterBodySpace"] is False, "Non-repeat Space on body must pause"
    assert res["scrollWidth"] <= res["innerWidth"] + 1, (
        f"[{label}] Dogfight horizontal overflow: {res['scrollWidth']} > {res['innerWidth']}"
    )

    # 5. Also verify homepage links & zero overflow at same viewport
    cdp.console_errors.clear()
    cdp.page_errors.clear()
    cdp.failed_local_status.clear()
    cdp.send("Page.navigate", {"url": f"{origin}/index.html"})
    cdp.drain(1.0)
    assert not cdp.page_errors, f"[{label}] Homepage page errors: {cdp.page_errors}"
    assert not cdp.console_errors, f"[{label}] Homepage console errors: {cdp.console_errors}"
    assert not cdp.failed_local_status, f"[{label}] Homepage failed local responses: {cdp.failed_local_status}"
    home_res = cdp.eval_js(
        """(() => ({
          hasWb: !!document.querySelector('a[href="s3-workbench.html"]'),
          hasDogfight: !!document.querySelector('a[href="demos/s3/arcade-dogfight/index.html"]'),
          hasSabino: !!document.querySelector('a[href="demos/s3/fly-sabino/index.html"]'),
          hasPyodide: !!document.querySelector('a[href="demos/s3/comms-pyodide/index.html"]'),
          scrollWidth: document.documentElement.scrollWidth,
          innerWidth: window.innerWidth,
        }))()"""
    )
    assert home_res["hasWb"] and home_res["hasDogfight"] and home_res["hasSabino"] and home_res["hasPyodide"], (
        f"[{label}] Missing homepage links: {home_res}"
    )
    assert home_res["scrollWidth"] <= home_res["innerWidth"] + 1, (
        f"[{label}] Homepage horizontal overflow: {home_res}"
    )
    print(
        f"PASS arcade-dogfight + home ({label} {width}x{height}): "
        f"0 ext hosts, tag/shield/rally verified (rally pts={res['rallyState']['points'][0]}), overflow=0"
    )


def main() -> int:
    chrome = _find_chrome()
    http_port = _free_port()
    cdp_port = _free_port()
    origin = f"http://127.0.0.1:{http_port}"

    handler = partial(_QuietHandler, directory=str(SITE))
    server = ThreadingHTTPServer(("127.0.0.1", http_port), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    user_dir = Path(tempfile.mkdtemp(prefix="cg-dogfight-cdp-"))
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
            _check_dogfight(cdp, origin, label, w, h, mob)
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
    print("ALL ARCADE DOGFIGHT & HOMEPAGE CHROME ACCEPTANCE CHECKS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
