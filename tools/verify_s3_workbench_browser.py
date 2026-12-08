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

    # Verify all 4 priority tabs, inspector toggle, provenance receipts, and mobile overflow
    res = cdp.eval_js(
        """(async () => {
          const out = {};
          const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
          // Open inspector if collapsed on mobile
          const insp = document.getElementById('wb-inspector');
          if (insp.hidden) document.getElementById('wb-toggle-inspector').click();
          await sleep(200);
          out.sabinoReceipt = document.getElementById('pv-receipt').textContent;
          out.sabinoModel = document.getElementById('pv-model').textContent;

          document.getElementById('st-flight').click();
          await sleep(150);
          out.flightModel = document.getElementById('pv-model').textContent;
          out.flightSrc = document.getElementById('wb-frame').getAttribute('src');

          document.getElementById('st-comms').click();
          await sleep(300);
          out.commsModel = document.getElementById('pv-model').textContent;
          out.commsSrc = document.getElementById('wb-frame').getAttribute('src');
          out.commsReceipt = document.getElementById('pv-receipt').textContent;

          document.getElementById('st-satcom').click();
          await sleep(200);
          out.satcomModel = document.getElementById('pv-model').textContent;
          out.satcomPresets = document.querySelectorAll('#wb-presets button').length;
          out.jobSchema = JSON.parse(document.getElementById('wb-job-json').textContent).schema;
          out.laneOptions = document.getElementById('wb-lane-select').options.length;
          out.scrollWidth = document.documentElement.scrollWidth;
          out.innerWidth = window.innerWidth;
          return out;
        })()"""
    )
    cdp.drain(0.6)
    assert not cdp.page_errors, f"[{label}] Page errors after tab switching: {cdp.page_errors}"
    assert "sitev2-" in res["sabinoReceipt"], f"[{label}] Sabino audit receipt did not load: {res}"
    assert res["flightModel"] == "flight.survey_valley_preview", f"[{label}] Flight tab failed: {res}"
    assert res["commsModel"] == "comms.tr38901_tdl" and "#tab-3gpp" in res["commsSrc"], f"[{label}] Comms tab failed: {res}"
    assert "SHA-256" in res["commsReceipt"], f"[{label}] Comms manifest receipt did not load: {res}"
    assert res["satcomModel"] == "satcom.orbit_kinematics" and res["satcomPresets"] == 3, f"[{label}] SATCOM tab failed: {res}"
    assert res["jobSchema"] == "s3-job-v1", f"[{label}] Unexpected job schema: {res}"
    assert res["laneOptions"] == 1, f"[{label}] Expected 1 reachable L0 lane: {res}"
    assert res["scrollWidth"] <= res["innerWidth"] + 1, (
        f"[{label}] Horizontal overflow: scrollWidth={res['scrollWidth']} > innerWidth={res['innerWidth']}"
    )
    print(f"PASS s3-workbench ({label} {width}x{height}): 4/4 studios, live receipts, s3-job-v1, overflow=0")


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
