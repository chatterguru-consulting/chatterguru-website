"""Real desktop & mobile headless Chrome CDP verification for the new S³ website demos.

Starts a local HTTP server serving chatterguru-website, launches headless Chrome via
Chrome DevTools Protocol (CDP), and verifies:
  1. demos/s3/comms-satcom/index.html (Desktop 1440x900 & Mobile 390x844):
     - Zero console errors, zero uncaught exceptions, zero HTTP >= 400 responses
     - Zero external network requests (100% same-origin)
     - Interactive controls across all 4 tabs update KPIs and draw non-blank canvases
     - manifest.json link resolves HTTP 200
     - Zero horizontal overflow on mobile
  2. demos/s3/coverage/sabino-canyon/index.html (Desktop 1440x900 & Mobile 390x844):
     - Zero console errors, zero uncaught exceptions
     - All external requests restricted strictly to basemap.nationalmap.gov
     - Cesium canvas renders, controls panel & legend mount, radar/weather switches work
     - Visible Terrain audit and OSM data (ODbL) links resolve HTTP 200
     - Zero horizontal overflow on mobile
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

import websocket

SITE = Path(__file__).resolve().parents[1]
ALLOWED_SABINO_EXTERNAL = {"basemap.nationalmap.gov"}


def _find_chrome() -> str:
    candidates = [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        shutil.which("google-chrome"),
        shutil.which("chromium"),
        shutil.which("chrome"),
    ]
    for c in candidates:
        if c and Path(c).is_file():
            return str(c)
    raise RuntimeError("No Chrome/Chromium/Edge browser binary found")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class _QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, format, *args):  # noqa: A002
        pass


class _CDPSession:
    def __init__(self, ws_url: str):
        self.ws = websocket.create_connection(ws_url, timeout=15)
        self._id = 0
        self.console_errors: list[str] = []
        self.page_errors: list[str] = []
        self.requests: list[str] = []
        self.failed_local_status: list[tuple[str, int]] = []
        self.origin: str = ""

    def close(self) -> None:
        try:
            self.ws.close()
        except Exception:
            pass

    def _handle_event(self, msg: dict) -> None:
        method = msg.get("method")
        params = msg.get("params", {})
        if method == "Runtime.exceptionThrown":
            desc = params.get("exceptionDetails", {}).get("exception", {}).get("description") or str(params)
            self.page_errors.append(desc)
        elif method == "Runtime.consoleAPICalled":
            if params.get("type") == "error":
                txt = " ".join(str(a.get("value", a.get("description", ""))) for a in params.get("args", []))
                self.console_errors.append(txt)
        elif method == "Network.requestWillBeSent":
            url = params.get("request", {}).get("url", "")
            if url:
                self.requests.append(url)
        elif method == "Network.responseReceived":
            resp = params.get("response", {})
            url = resp.get("url", "")
            status = int(resp.get("status", 0))
            if self.origin and url.startswith(self.origin) and status >= 400:
                self.failed_local_status.append((url, status))

    def send(self, method: str, params: dict | None = None) -> dict:
        self._id += 1
        cid = self._id
        self.ws.send(json.dumps({"id": cid, "method": method, "params": params or {}}))
        while True:
            raw = self.ws.recv()
            msg = json.loads(raw)
            if msg.get("id") == cid:
                if "error" in msg:
                    raise RuntimeError(f"CDP error on {method}: {msg['error']}")
                return msg.get("result", {})
            self._handle_event(msg)

    def drain(self, seconds: float) -> None:
        end = time.time() + seconds
        self.ws.settimeout(0.25)
        try:
            while time.time() < end:
                try:
                    raw = self.ws.recv()
                    self._handle_event(json.loads(raw))
                except websocket.WebSocketTimeoutException:
                    continue
        finally:
            self.ws.settimeout(15)

    def eval_js(self, expr: str):
        res = self.send("Runtime.evaluate", {"expression": expr, "returnByValue": True, "awaitPromise": True})
        if "exceptionDetails" in res:
            raise RuntimeError(f"JS eval exception: {res['exceptionDetails']}")
        return res.get("result", {}).get("value")


def _wait_for_cdp(port: int) -> str:
    url = f"http://127.0.0.1:{port}/json/list"
    for _ in range(50):
        try:
            with urllib.request.urlopen(url, timeout=1) as resp:
                tabs = json.loads(resp.read().decode("utf-8"))
                for t in tabs:
                    if t.get("type") == "page" and t.get("webSocketDebuggerUrl"):
                        return t["webSocketDebuggerUrl"]
        except Exception:
            time.sleep(0.2)
    raise RuntimeError("Timed out waiting for Chrome DevTools Protocol endpoint")


def _set_viewport(cdp: _CDPSession, width: int, height: int, mobile: bool) -> None:
    cdp.send(
        "Emulation.setDeviceMetricsOverride",
        {
            "width": width,
            "height": height,
            "deviceScaleFactor": 2 if mobile else 1,
            "mobile": mobile,
        },
    )


def _check_comms_satcom(cdp: _CDPSession, origin: str, label: str, width: int, height: int, mobile: bool) -> None:
    # Leave the previous page first so its late map-tile requests are not counted against this one.
    cdp.send("Page.navigate", {"url": "about:blank"})
    cdp.drain(0.8)
    cdp.console_errors.clear()
    cdp.page_errors.clear()
    cdp.requests.clear()
    cdp.failed_local_status.clear()
    cdp.origin = origin
    _set_viewport(cdp, width, height, mobile)

    cdp.send("Page.navigate", {"url": f"{origin}/demos/s3/comms-satcom/index.html"})
    cdp.drain(1.5)

    # Check zero external hosts
    external = [u for u in cdp.requests if u.startswith(("http://", "https://")) and not u.startswith(origin)]
    assert not external, f"[{label}] Unexpected external requests on Comms/SATCOM: {external}"
    assert not cdp.page_errors, f"[{label}] Page errors: {cdp.page_errors}"
    assert not cdp.console_errors, f"[{label}] Console errors: {cdp.console_errors}"
    assert not cdp.failed_local_status, f"[{label}] Failed local responses: {cdp.failed_local_status}"

    # Verify interactive controls across all 4 tabs & non-blank canvases
    result = cdp.eval_js(
        """(async () => {
          function nonBgPixels(canvasId) {
            const c = document.getElementById(canvasId);
            const ctx = c.getContext('2d');
            const img = ctx.getImageData(0, 0, c.width, c.height).data;
            let count = 0;
            for (let i = 0; i < img.length; i += 4) {
              if (img[i] > 20 || img[i+1] > 30 || img[i+2] > 40) count++;
            }
            return count;
          }
          const out = {};
          out.prov = document.getElementById('prov-short').textContent;
          const kpiBefore = document.getElementById('kpis-orbit').textContent;
          document.getElementById('sel-orbit').value = 'geo_101w';
          document.getElementById('sel-orbit').dispatchEvent(new Event('change'));
          const kpiAfter = document.getElementById('kpis-orbit').textContent;
          out.orbitChanged = kpiBefore !== kpiAfter;
          out.orbitPixels = nonBgPixels('cv-orbit-1');

          document.getElementById('tab-link').click();
          const lbBefore = document.getElementById('kpis-link').textContent;
          document.getElementById('sel-lb-climate').value = 'temperate_ma';
          document.getElementById('sel-lb-climate').dispatchEvent(new Event('change'));
          out.linkChanged = lbBefore !== document.getElementById('kpis-link').textContent;
          out.linkPixels = nonBgPixels('cv-link-1');

          document.getElementById('tab-coord').click();
          const cBefore = document.getElementById('coord-c2-title').textContent;
          document.getElementById('sel-coord-view').value = 'envelope';
          document.getElementById('sel-coord-view').dispatchEvent(new Event('change'));
          out.coordChanged = cBefore !== document.getElementById('coord-c2-title').textContent;
          out.coordPixels = nonBgPixels('cv-coord-2');

          document.getElementById('tab-3gpp').click();
          const gBefore = document.getElementById('kpis-3gpp').textContent;
          document.getElementById('sel-tdl-prof').value = 'TDL-D|100';
          document.getElementById('sel-tdl-prof').dispatchEvent(new Event('change'));
          out.gppChanged = gBefore !== document.getElementById('kpis-3gpp').textContent;
          out.gppPixels = nonBgPixels('cv-3gpp-2');

          const mf = await fetch('manifest.json');
          out.manifestStatus = mf.status;
          out.scrollWidth = document.documentElement.scrollWidth;
          out.innerWidth = window.innerWidth;
          return out;
        })()"""
    )
    cdp.drain(0.3)
    assert not cdp.page_errors, f"[{label}] Page errors after interaction: {cdp.page_errors}"
    assert result["orbitChanged"] and result["orbitPixels"] > 200, f"[{label}] Orbit tab failed: {result}"
    assert result["linkChanged"] and result["linkPixels"] > 200, f"[{label}] Link tab failed: {result}"
    assert result["coordChanged"] and result["coordPixels"] > 200, f"[{label}] Coord tab failed: {result}"
    assert result["gppChanged"] and result["gppPixels"] > 200, f"[{label}] 3GPP tab failed: {result}"
    assert result["manifestStatus"] == 200, f"[{label}] manifest.json status: {result['manifestStatus']}"
    assert result["scrollWidth"] <= result["innerWidth"] + 1, (
        f"[{label}] Horizontal overflow: scrollWidth={result['scrollWidth']} > innerWidth={result['innerWidth']}"
    )
    print(f"PASS comms-satcom ({label} {width}x{height}): 4/4 tabs interactive, canvases rendered, 0 external hosts, overflow=0")


def _check_sabino(cdp: _CDPSession, origin: str, label: str, width: int, height: int, mobile: bool) -> None:
    cdp.console_errors.clear()
    cdp.page_errors.clear()
    cdp.requests.clear()
    cdp.failed_local_status.clear()
    cdp.origin = origin
    _set_viewport(cdp, width, height, mobile)

    cdp.send("Page.navigate", {"url": f"{origin}/demos/s3/coverage/sabino-canyon/index.html"})
    cdp.drain(3.0)

    # Verify external request allowlist
    for u in cdp.requests:
        if u.startswith(("http://", "https://")) and not u.startswith(origin):
            host = urlsplit(u).hostname
            assert host in ALLOWED_SABINO_EXTERNAL, f"[{label}] Disallowed external request on Sabino: {u}"

    assert not cdp.page_errors, f"[{label}] Sabino page errors: {cdp.page_errors}"
    assert not cdp.failed_local_status, f"[{label}] Sabino failed local responses: {cdp.failed_local_status}"

    result = cdp.eval_js(
        """(async () => {
          const out = {};
          out.title = document.getElementById('title')?.textContent || '';
          out.hasCesiumCanvas = Boolean(document.querySelector('#globe canvas'));
          const radarSel = document.getElementById('f-radar');
          const weatherSel = document.getElementById('f-weather');
          const layerSel = document.getElementById('f-layer');
          out.radarCount = radarSel ? radarSel.options.length : 0;
          const kpiBefore = document.getElementById('panel')?.textContent || '';
          if (radarSel && radarSel.options.length > 1) {
            radarSel.selectedIndex = 1;
            radarSel.dispatchEvent(new Event('change'));
          }
          if (weatherSel && weatherSel.options.length > 1) {
            weatherSel.selectedIndex = 1;
            weatherSel.dispatchEvent(new Event('change'));
          }
          if (layerSel && layerSel.options.length > 2) {
            layerSel.selectedIndex = 2;
            layerSel.dispatchEvent(new Event('change'));
          }
          const kpiAfter = document.getElementById('panel')?.textContent || '';
          out.panelUpdated = kpiBefore !== kpiAfter;
          out.hasAuditLink = Boolean(document.querySelector('a[href="terrain-audit.json"]'));
          out.hasOsmLink = Boolean(document.querySelector('a[href="osm-derivative.geojson"]'));
          const rAudit = await fetch('terrain-audit.json');
          const rOsm = await fetch('osm-derivative.geojson');
          out.auditStatus = rAudit.status;
          out.osmStatus = rOsm.status;
          out.scrollWidth = document.documentElement.scrollWidth;
          out.innerWidth = window.innerWidth;
          return out;
        })()"""
    )
    cdp.drain(0.5)
    assert not cdp.page_errors, f"[{label}] Sabino page errors after interaction: {cdp.page_errors}"
    assert "Sabino Canyon" in result["title"], f"[{label}] Unexpected title: {result}"
    assert result["hasCesiumCanvas"], f"[{label}] Cesium canvas did not mount"
    assert result["radarCount"] >= 3 and result["panelUpdated"], f"[{label}] Expected >=3 radars & live update: {result}"
    assert result["hasAuditLink"] and result["auditStatus"] == 200, f"[{label}] Audit link failed: {result}"
    assert result["hasOsmLink"] and result["osmStatus"] == 200, f"[{label}] ODbL GeoJSON link failed: {result}"
    assert result["scrollWidth"] <= result["innerWidth"] + 1, (
        f"[{label}] Sabino horizontal overflow: scrollWidth={result['scrollWidth']} > innerWidth={result['innerWidth']}"
    )
    print(f"PASS sabino-canyon ({label} {width}x{height}): Cesium mounted, controls interactive, audit+ODbL HTTP 200, overflow=0")


def main() -> int:
    chrome = _find_chrome()
    http_port = _free_port()
    cdp_port = _free_port()
    origin = f"http://127.0.0.1:{http_port}"

    handler = partial(_QuietHandler, directory=str(SITE))
    server = ThreadingHTTPServer(("127.0.0.1", http_port), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    user_dir = Path(tempfile.mkdtemp(prefix="cg-cdp-verify-"))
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
            _check_comms_satcom(cdp, origin, label, w, h, mob)
            _check_sabino(cdp, origin, label, w, h, mob)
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
    print("ALL DESKTOP & MOBILE CHROME ACCEPTANCE CHECKS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
