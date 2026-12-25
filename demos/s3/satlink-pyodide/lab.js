/* S³ satellite link lab page. All numbers come from the Python worker; this file only draws them. */
(function () {
  "use strict";
  const $ = (id) => document.getElementById(id);
  if (new URLSearchParams(location.search).get("embed") === "1") document.body.classList.add("embed");

  // Limits match PARAMETERS in link_web_reference.py, which checks them again. log: slider moves in ratios.
  const FIELDS = [
    { id: "altitude_km", group: "orbit", label: "Altitude", unit: "km", min: 300, max: 20000, log: true, only: "circular" },
    { id: "inclination_deg", group: "orbit", label: "Inclination", unit: "°", min: 0, max: 98, step: 1, only: "circular" },
    { id: "geo_offset_deg", group: "orbit", label: "Satellite east of the station", unit: "°", min: -60, max: 60, step: 1, only: "geo" },
    { id: "frequency_ghz", group: "signal", label: "Frequency", unit: "GHz", min: 1, max: 50, step: 0.5 },
    { id: "eirp_dbw", group: "signal", label: "Satellite transmit power (EIRP)", unit: "dBW", min: 0, max: 70, step: 1 },
    { id: "rate_mbps", group: "signal", label: "Data rate", unit: "Mbps", min: 0.01, max: 2000, log: true },
    { id: "required_ebn0_db", group: "signal", label: "Eb/N0 needed", unit: "dB", min: -2, max: 20, step: 0.5 },
    { id: "dish_m", group: "ground", label: "Dish diameter", unit: "m", min: 0.2, max: 13, log: true },
    { id: "receiver_temp_k", group: "ground", label: "Receiver noise", unit: "K", min: 20, max: 1000, step: 10 },
    { id: "station_lat_deg", group: "ground", label: "Latitude", unit: "° N", min: 0, max: 65, step: 1 },
    { id: "min_elevation_deg", group: "ground", label: "Lowest usable angle", unit: "°", min: 5, max: 40, step: 1 },
    { id: "rain_mm_h", group: "weather", label: "Rain rate exceeded 0.01% of the year", unit: "mm/h", min: 0, max: 150, step: 1 },
    { id: "exceedance_pct", group: "weather", label: "Plan for rain this rare", unit: "% of the year", min: 0.001, max: 5, log: true },
  ];
  const COMMON = { inclination_deg: 53, geo_offset_deg: 0, frequency_ghz: 20, required_ebn0_db: 4, receiver_temp_k: 150, station_lat_deg: 40, min_elevation_deg: 10, rain_mm_h: 42, exceedance_pct: 0.1 };
  const PRESETS = {
    leo: { ...COMMON, orbit: "circular", altitude_km: 550, eirp_dbw: 36, rate_mbps: 100, dish_m: 0.6 },
    meo: { ...COMMON, orbit: "circular", altitude_km: 8000, eirp_dbw: 48, rate_mbps: 100, dish_m: 1.2 },
    geo: { ...COMMON, orbit: "geo", altitude_km: 550, eirp_dbw: 54, rate_mbps: 50, dish_m: 1.2 },
  };
  const BUDGET_ROWS = [
    ["Satellite transmit power (EIRP)", (b, i) => i.eirp_dbw, "dBW"],
    ["Spreading over distance", (b) => -b.free_space_db, "dB"],
    ["Air (oxygen and water vapour)", (b) => -b.gas_db, "dB"],
    ["Rain, cloud and flicker", (b) => -(b.atmosphere_total_db - b.gas_db), "dB"],
    ["Pointing and other losses", (b) => -b.other_losses_db, "dB"],
    ["Dish gain", (b) => b.dish_gain_dbi, "dBi"],
    ["System noise", (b) => b.system_temp_k, "K"],
    ["Signal per bit against noise (Eb/N0)", (b) => b.ebn0_db, "dB"],
    ["Needed", (b, i) => i.required_ebn0_db, "dB"],
    ["Margin left", (b) => b.margin_db, "dB"],
  ];

  let worker = null, ready = false, busy = false, queued = false, orbit = "circular", receipt = null, timer = 0;

  function say(text, bad) { $("status").textContent = text; $("status").classList.toggle("bad", Boolean(bad)); }
  function tidy(v) { return Number(v.toPrecision(v >= 1000 ? 4 : 3)); }
  function show(v) { return v.toLocaleString("en-US", { maximumFractionDigits: 3 }); }
  function signed(v, digits = 1) {
    const text = Math.abs(v).toFixed(digits);
    return Number(text) === 0 ? text : (v > 0 ? "+" : "−") + text;
  }
  function el(tag, text, attrs = {}) {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
    return node;
  }

  const inputs = {};
  for (const f of FIELDS) {
    const wrap = el("div", undefined, { class: "field" });
    const input = el("input", undefined, { type: "range", id: `in-${f.id}` });
    input.min = f.log ? Math.log10(f.min) : f.min;
    input.max = f.log ? Math.log10(f.max) : f.max;
    input.step = f.log ? "any" : f.step;
    const out = el("output", "", { for: input.id });
    wrap.append(el("label", f.label, { for: input.id }), out, input);
    $(`f-${f.group}`).append(wrap);
    const read = () => (f.log ? Math.min(f.max, Math.max(f.min, tidy(10 ** Number(input.value)))) : Number(input.value));
    const label = () => {
      const unit = f.unit.startsWith("°") ? f.unit : ` ${f.unit}`;
      out.textContent = show(read()) + unit;
      input.setAttribute("aria-valuetext", out.textContent);
    };
    if (f.log) {
      // "any" steps make arrow keys jump too far on a ratio slider; move 1% of the track instead.
      input.addEventListener("keydown", (e) => {
        const way = { ArrowRight: 1, ArrowUp: 1, ArrowLeft: -1, ArrowDown: -1 }[e.key];
        if (!way) return;
        e.preventDefault();
        input.value = Number(input.value) + way * (input.max - input.min) / 100;
        input.dispatchEvent(new Event("input", { bubbles: true }));
      });
    }
    input.addEventListener("input", () => { label(); press(null); schedule(); });
    inputs[f.id] = { read, wrap, only: f.only, set(v) { input.value = f.log ? Math.log10(v) : v; label(); } };
  }
  function press(name) {
    for (const b of $("presets").children) b.setAttribute("aria-pressed", String(b.dataset.preset === name));
  }
  function applyPreset(name) {
    orbit = PRESETS[name].orbit;
    for (const [id, field] of Object.entries(inputs)) {
      field.set(PRESETS[name][id]);
      field.wrap.hidden = Boolean(field.only && field.only !== orbit);
    }
    press(name);
    schedule();
  }
  $("presets").addEventListener("click", (e) => { if (e.target.dataset.preset) applyPreset(e.target.dataset.preset); });
  $("controls").addEventListener("submit", (e) => e.preventDefault());

  function schedule() { clearTimeout(timer); timer = setTimeout(run, 60); }
  function run() {
    if (!ready) return;
    if (busy) { queued = true; return; } // only the newest settings matter
    busy = true;
    const params = { orbit };
    for (const [id, field] of Object.entries(inputs)) if (!field.only || field.only === orbit) params[id] = field.read();
    worker.postMessage({ type: "run", params });
  }

  const SVG = "http://www.w3.org/2000/svg";
  function svg(tag, attrs, text) {
    const node = document.createElementNS(SVG, tag);
    for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
    if (text !== undefined) node.textContent = text;
    return node;
  }
  function clockTicks(lo, hi, count) {
    const step = [15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200, 14400].find((s) => (hi - lo) / s <= count) || 28800;
    const out = [];
    for (let v = Math.ceil(lo / step) * step; v <= hi; v += step) out.push(v);
    return out;
  }
  function ticks(lo, hi, count) {
    const raw = (hi - lo) / count, mag = 10 ** Math.floor(Math.log10(raw));
    const step = [1, 2, 2.5, 5, 10].find((m) => m * mag >= raw) * mag;
    const out = [];
    for (let v = Math.ceil(lo / step - 1e-9) * step; v <= hi + step * 1e-6; v += step) out.push(Math.abs(v) < step / 1e6 ? 0 : v);
    return out;
  }
  function plot(box, x, series, { unit, xText, xLabel, xTicks = ticks, zero, digits = 1, name }) {
    const tip = el("div", "", { class: "tip", hidden: "" });
    const w = box.clientWidth, h = box.clientHeight;
    if (w < 40) return;
    const pad = { l: 48, r: 14, t: 12, b: 38 };
    let lo = Math.min(...series.flatMap((s) => s.y)), hi = Math.max(...series.flatMap((s) => s.y));
    if (zero) { lo = Math.min(lo, 0); hi = Math.max(hi, 0); }
    const room = Math.max(hi - lo, 1) * 0.08;
    lo -= room; hi += room;
    const x0 = x[0], x1 = x[x.length - 1];
    const px = (v) => pad.l + (x1 > x0 ? (v - x0) / (x1 - x0) : 0.5) * (w - pad.l - pad.r);
    const py = (v) => pad.t + (hi - v) / (hi - lo) * (h - pad.t - pad.b);
    const root = svg("svg", { viewBox: `0 0 ${w} ${h}`, role: "img", "aria-label": name });
    for (const v of ticks(lo, hi, h > 230 ? 6 : 5)) {
      root.append(svg("line", { x1: pad.l, x2: w - pad.r, y1: py(v), y2: py(v), stroke: "#9ab0c4", "stroke-opacity": 0.14 }));
      root.append(svg("text", { x: pad.l - 7, y: py(v) + 4, "text-anchor": "end" }, String(Number(v.toFixed(3))).replace("-", "−")));
    }
    for (const v of xTicks(x0, x1, Math.max(2, Math.floor(w / 80)))) {
      root.append(svg("text", { x: px(v), y: h - pad.b + 17, "text-anchor": "middle" }, xText(v)));
    }
    root.append(svg("text", { x: pad.l + (w - pad.l - pad.r) / 2, y: h - 5, "text-anchor": "middle" }, xLabel));
    if (zero) root.append(svg("line", { x1: pad.l, x2: w - pad.r, y1: py(0), y2: py(0), stroke: "#e8f0f6", "stroke-opacity": 0.65 }));
    for (const s of series) {
      root.append(svg("path", { d: "M" + x.map((v, i) => `${px(v).toFixed(1)},${py(s.y[i]).toFixed(1)}`).join("L"), fill: "none", stroke: s.color, "stroke-width": 2, "stroke-linejoin": "round" }));
    }
    const cross = svg("g", { visibility: "hidden" });
    const rule = svg("line", { y1: pad.t, y2: h - pad.b, stroke: "#e8f0f6", "stroke-opacity": 0.45 });
    const dots = series.map((s) => svg("circle", { r: 4.5, fill: s.color, stroke: "#09111b", "stroke-width": 2 }));
    cross.append(rule, ...dots);
    root.append(cross);
    root.addEventListener("pointermove", (e) => {
      const at = x0 + (e.clientX - root.getBoundingClientRect().left - pad.l) / (w - pad.l - pad.r) * (x1 - x0);
      let i = 0;
      x.forEach((v, k) => { if (Math.abs(v - at) < Math.abs(x[i] - at)) i = k; });
      rule.setAttribute("x1", px(x[i])); rule.setAttribute("x2", px(x[i]));
      dots.forEach((d, k) => { d.setAttribute("cx", px(x[i])); d.setAttribute("cy", py(series[k].y[i])); });
      cross.setAttribute("visibility", "visible");
      tip.textContent = [xText(x[i]), ...series.map((s) => `${s.name}: ${zero ? signed(s.y[i], digits) : s.y[i].toFixed(digits)} ${unit}`)].join("\n");
      tip.hidden = false;
      tip.style.left = `${Math.max(4, Math.min(w - tip.offsetWidth - 4, px(x[i]) > w / 2 ? px(x[i]) - tip.offsetWidth - 12 : px(x[i]) + 12))}px`;
    });
    root.addEventListener("pointerleave", () => { tip.hidden = true; cross.setAttribute("visibility", "hidden"); });
    box.replaceChildren(root, tip);
  }

  function clock(seconds) {
    const s = Math.round(seconds);
    return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
  }
  function figure(title, value, note) {
    const box = el("div"), dd = el("dd", value);
    if (note) dd.append(el("small", note));
    box.append(el("dt", title), dd);
    return box;
  }
  function draw() {
    const r = receipt.result, s = r.summary, pass = r.orbit === "circular";
    const verdict = (m) => (m >= 0 ? "✓ link works" : "✕ no link");
    const where = pass ? " at the highest point" : "";
    $("figures").replaceChildren(
      figure("Margin in clear sky", `${signed(s.clear_margin_db)} dB`, verdict(s.clear_margin_db) + where),
      figure("Margin in rain", `${signed(s.rain_margin_db)} dB`, verdict(s.rain_margin_db) + where),
      pass ? figure("Pass usable in rain", `${s.pass_closed_rain_pct.toFixed(0)}%`, `${s.pass_closed_clear_pct.toFixed(0)}% in clear sky`)
        : figure("Signal delay", `${s.one_way_delay_ms.toFixed(0)} ms`, "one way"),
      pass ? figure("Pass length", `${clock(s.pass_duration_s)}`, `minutes; ${s.passes_per_day} passes in 24 hours`)
        : figure("Angle above horizon", `${s.peak_elevation_deg.toFixed(1)}°`, "from your station"),
      figure("Distance", `${Math.round(s.range_at_peak_km).toLocaleString("en-US")} km`, pass ? "at the highest point" : "to the satellite"),
    );
    $("mini").textContent = `Margin: clear ${signed(s.clear_margin_db)} dB, rain ${signed(s.rain_margin_db)} dB`;
    $("margin-title").textContent = pass ? "Link margin during the best pass (dB)" : "Link margin by station latitude (dB)";
    $("budget-title").textContent = pass ? "Where the signal goes, at the highest point" : "Where the signal goes, at your station";
    const axis = pass ? { xText: clock, xTicks: clockTicks, xLabel: "Time since the satellite came into view (min:s)" } : { xText: (v) => `${v}°`, xLabel: "Station latitude" };
    $("doppler-panel").hidden = !pass; // before drawing: it changes how wide its neighbour is
    plot($("plot-margin"), r.x.values, [
      { name: "Clear sky", y: r.clear_margin_db, color: "#3987e5" },
      { name: "Rain", y: r.rain_margin_db, color: "#d95926" },
    ], { ...axis, unit: "dB", zero: true, name: "Link margin in clear sky and rain" });
    plot($("plot-elevation"), r.x.values, [{ name: "Elevation", y: r.elevation_deg, color: "#7fd3cf" }], { ...axis, unit: "degrees", name: "Satellite elevation" });
    if (pass) plot($("plot-doppler"), r.x.values, [{ name: "Doppler", y: r.doppler_khz, color: "#7fd3cf" }], { ...axis, unit: "kHz", zero: true, name: "Doppler shift" });

    $("budget").tBodies[0].replaceChildren(...BUDGET_ROWS.map(([label, term, unit], i) => {
      const tr = el("tr", undefined, i === BUDGET_ROWS.length - 1 ? { class: "total" } : {});
      tr.append(el("th", label, { scope: "row" }), ...["clear", "rain"].map((k) => {
        const v = term(r.budget[k], r.inputs);
        return el("td", `${unit === "K" ? v.toFixed(0) : signed(v)} ${unit}`);
      }));
      return tr;
    }));

    const columns = [[pass ? "Seconds" : "Latitude (°)", r.x.values], ["Clear margin (dB)", r.clear_margin_db], ["Rain margin (dB)", r.rain_margin_db], ["Elevation (°)", r.elevation_deg], ["Distance (km)", r.slant_range_km]];
    if (pass) columns.push(["Doppler (kHz)", r.doppler_khz]);
    const head = el("tr");
    head.append(...columns.map(([name]) => el("th", name, { scope: "col" })));
    $("values").tHead.replaceChildren(head);
    $("values").tBodies[0].replaceChildren(...r.x.values.map((_, i) => {
      const tr = el("tr");
      tr.append(...columns.map(([, values]) => el("td", String(values[i]).replace("-", "−"))));
      return tr;
    }));
    $("assumptions").replaceChildren(...r.assumptions.map((a) => el("li", a)));
    $("identity").textContent = `Source commit ${receipt.source_commit.slice(0, 12)}, package ${receipt.package_sha256.slice(0, 12)}.`;
  }

  function onMessage({ data: m }) {
    if (m.type === "status") say(m.message);
    else if (m.type === "ready") {
      ready = true;
      $("intro").hidden = true;
      $("lab").hidden = $("mini").hidden = false;
      applyPreset("leo");
    } else if (m.type === "result") {
      busy = false;
      if (queued) { queued = false; run(); }
      const ok = m.receipt.status === "completed";
      $("results").classList.toggle("stale", !ok);
      $("save").disabled = !ok;
      if (!ok) $("mini").textContent = "No link with these settings";
      if (ok) {
        receipt = m.receipt;
        say(`Python answered in ${m.receipt.compute_ms.toFixed(0)} ms, on this device.`);
        draw();
      } else say(m.receipt.message, true);
    } else if (m.type === "error") fail(m.message);
  }
  function fail(message) {
    worker.terminate();
    worker = null; ready = busy = queued = false;
    $("intro").hidden = false;
    $("lab").hidden = $("mini").hidden = true;
    $("start").disabled = false;
    say(`Python could not run: ${message}. Check your connection and try again, or use the ready-made results.`, true);
  }
  $("start").addEventListener("click", () => {
    $("start").disabled = true;
    say("Starting…");
    worker = new Worker("worker.js");
    worker.onmessage = onMessage;
    worker.onerror = (e) => { if (worker) fail(e.message || "the download was blocked or you are offline"); };
    worker.postMessage({ type: "init", consent: true });
  });
  $("save").addEventListener("click", () => {
    const url = URL.createObjectURL(new Blob([JSON.stringify(receipt, null, 2)], { type: "application/json" }));
    el("a", undefined, { href: url, download: "satellite-link-lab.json" }).click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  });
  let width = innerWidth;
  addEventListener("resize", () => { if (innerWidth !== width && receipt && ready) { width = innerWidth; draw(); } });
})();
