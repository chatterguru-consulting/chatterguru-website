/* Signal Journey page. Every number and explanation comes from the Python worker; this file only draws them. */
(function () {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const BASE = { uplink: false, repair: false, signal_db: 15, tries: 1, modulation: "QPSK", control: "assumed", spreading: false, seed: 2027 };
  const EXAMPLES = {
    plain: BASE,
    repair: { ...BASE, repair: true },
    again: { ...BASE, repair: true, signal_db: 2, tries: 4 },
    silent: { ...BASE, repair: true, signal_db: 2, tries: 4, uplink: true, control: "sent" },
  };
  // The five leadership steps, and the stage whose comparison speaks for each.
  const GROUPS = {
    package: ["Package", "source_bits"], protect: ["Protect", "ldpc_encode"], on_air: ["Put on the air", "ofdm_modulate"],
    cross_air: ["Cross the air", "fading"], recover: ["Recover", "ldpc_decode"],
  };
  const FACTS = {
    message_bits: "Message bits", check_bits: "Check bits added", code_blocks: "Code blocks", zeros_added: "Zeros added",
    base_graph: "Base graph", lifting_size: "Lifting size", repair_bits_available: "Repair bits available",
    redundancy_version: "Redundancy version", bits_sent: "Bits sent", code_rate: "Code rate", bits_flipped: "Bits flipped",
    bits_per_symbol: "Bits per symbol", symbols: "Symbols", tones_per_symbol: "Tones per symbol", resource_blocks: "Resource blocks",
    bandwidth_khz: "Bandwidth, kHz", pilot_share: "Share used by pilots", samples: "Samples", duration_us: "Duration, µs",
    peak_to_average_db: "Peak above average, dB", data_peak_to_average_db: "Peak above average, data only, dB", paths: "Echo paths",
    rms_delay_spread_ns: "RMS delay spread, ns", longest_delay_ns: "Longest delay, ns", cyclic_prefix_ns: "Cyclic prefix, ns",
    max_doppler_hz: "Largest Doppler shift, Hz", sent_after_ms: "Sent after, ms", es_n0_db: "Es/N₀, dB", fft_size: "FFT size",
    evm_percent: "Error vector, %", wrong_bits_before_repair: "Wrong bits before repair", never_received: "Bits never received",
    passes: "Decoder passes", failed_checks_before: "Failed checks before", failed_checks_after: "Failed checks after",
    accepted: "Check passed", code_blocks_passed: "Code blocks passed", wrong_bits: "Wrong message bits", bit_error_rate: "Bit error rate",
  };
  const KINDS = { bits: "Filled is 1, empty is 0", points: "Each dot is one symbol", grid: "Tones upward, time across. Brighter is stronger",
    wave: "Strength over time" };

  let worker = null, busy = false, queued = false, timer = 0, jobId = 0;
  let params = { ...BASE }, sentText = "Meet at the lighthouse at noon.", level = "leadership", lesson = null, tryIndex = 0, stepIndex = 0, started = null;

  function el(tag, text, cls) {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (cls) node.className = cls;
    return node;
  }
  function say(text, bad) { $("status").textContent = text; $("status").classList.toggle("bad", Boolean(bad)); }
  const count = (n, one, many = one + "s") => `${n.toLocaleString("en-US")} ${n === 1 ? one : many}`;

  // ------------------------------------------------------------------ settings
  function same(a, b) { return Object.keys(a).every((k) => a[k] === b[k]); }
  function syncControls() {
    const p = params;
    for (const b of $("direction").children) b.setAttribute("aria-pressed", String((b.dataset.uplink === "1") === p.uplink));
    for (const b of $("examples").children) b.setAttribute("aria-pressed", String(same(EXAMPLES[b.dataset.example], p)));
    $("signal").value = p.signal_db;
    $("signal-label").textContent = level === "leadership" ? "Signal strength over noise" : "Es/N₀";
    $("signal-out").textContent = `${p.signal_db} dB`;
    $("signal").setAttribute("aria-valuetext", `${p.signal_db} decibels`);
    $("repair").checked = p.repair;
    $("repair-only").hidden = !p.repair;
    $("tries").value = p.tries;
    $("tries-out").textContent = p.tries;
    $("control-label").textContent = p.uplink ? "Permission to send, from the base station" : "Note that says how to read the message";
    $("control").value = p.control;
    $("spreading-row").hidden = !p.uplink;
    $("spreading").checked = p.spreading;
    $("modulation").value = p.modulation;
    $("now").textContent = `· ${p.uplink ? "from" : "to"} the phone, ${p.signal_db} dB, ${p.repair ? "repair on" : "no repair"}`;
  }
  function change(update) {
    params = { ...params, ...update };
    if (!params.repair) Object.assign(params, { tries: 1, control: "assumed" });
    if (!params.uplink) params.spreading = false;
    syncControls();
    clearTimeout(timer);
    timer = setTimeout(run, 200);
  }

  // ------------------------------------------------------------------ the worker
  function run() {
    clearTimeout(timer);
    if (busy) { queued = true; return; }
    busy = true;
    $("result").classList.add("stale");
    $("step").classList.add("stale");
    worker.postMessage({ type: "run", id: ++jobId, params: { ...params, text: sentText } });
  }
  function failed(text) {
    $("result").classList.toggle("stale", Boolean(lesson));
    say(lesson ? `${text}. The last result is still shown.` : text, true);
  }
  function receive(event) {
    const msg = event.data;
    if (msg.type === "status") { say(msg.message); return; }
    if (msg.type === "ready") {
      started = msg;
      $("intro").hidden = true; $("lab").hidden = false; $("nav").hidden = false;
      $("text").value = sentText;
      say("");
      syncControls();
      run();
      return;
    }
    busy = false;
    if (msg.type === "error") {
      failed(started ? `${msg.message}. Reload the page if this happens again` : msg.message);
      if (!started) { $("start").disabled = false; worker.terminate(); worker = null; }
    } else if (msg.receipt.status !== "completed") {
      failed(msg.receipt.message);
    } else {
      say("");
      lesson = msg.receipt.result;
      tryIndex = lesson.tries.length - 1;
      stepIndex = Math.min(stepIndex, steps().length - 1);
      $("receipt").textContent = `Python in this browser took ${msg.receipt.compute_ms} ms. Pyodide ${msg.receipt.pyodide_version}, ` +
        `S³ commit ${msg.receipt.source_commit.slice(0, 12)}, package ${msg.receipt.package_sha256.slice(0, 12)}, ` +
        `${started.files} files checked, echoes number ${lesson.inputs.seed}.`;
      $("result").classList.remove("stale");
      $("step").classList.remove("stale");
      draw();
    }
    if (queued) { queued = false; run(); }
  }
  $("start").disabled = false; // disabled in the page, so it never looks ready without this script
  $("start").addEventListener("click", () => {
    $("start").disabled = true;
    worker = new Worker("worker.js");
    worker.onmessage = receive;
    worker.onerror = () => receive({ data: { type: "error", message: "The lesson could not start. Check your connection and try again" } });
    worker.postMessage({ type: "init", consent: true });
  });

  // ------------------------------------------------------------------ the result
  function showText(node, chars) {
    node.replaceChildren();
    let part = null;
    for (const c of chars) {
      if (!part || part.ok !== c.ok) { part = { ok: c.ok, node: el(c.ok ? "span" : "mark") }; node.append(part.node); }
      part.node.textContent += c.char;
    }
  }
  function verdict(t) {
    if (!t.transmitted) return ["The phone stayed silent. It had no permission to send.", false];
    if (!t.received) return ["The message could not be read. The note that explains it was missing.", false];
    const wrong = `${count(t.wrong_bits, "bit")} of ${t.message_bits} wrong`;
    if (t.accepted === null) return [t.wrong_bits ? `${wrong}. Nothing repaired them.` : "Every bit arrived right.", t.wrong_bits === 0];
    return t.accepted ? ["The check passed. The message is accepted.", true] : [`The check failed: ${wrong}.`, false];
  }
  function drawResult() {
    const t = lesson.tries[tryIndex];
    $("sent").textContent = lesson.inputs.text;
    $("received-title").textContent = `Received by the ${lesson.inputs.uplink ? "base station" : "phone"}`;
    if (t.received) showText($("received"), t.received); else $("received").textContent = "Nothing";
    const [text, good] = verdict(t);
    $("verdict").textContent = text;
    $("verdict").className = `verdict ${good ? "good" : "bad"}`;
    const more = tryIndex < lesson.tries.length - 1;
    let note = "";
    if (!good && t.accepted !== null && !more && lesson.inputs.tries > 1) note = "No tries are left.";
    else if (more) note = "So there was another try.";
    else if (tryIndex > 0 && good) note = `It took ${tryIndex + 1} tries. ${lesson.words.again[level]}`;
    else if (!lesson.inputs.repair && t.wrong_bits) note = "Turn on error repair to see the difference.";
    $("note").textContent = note;
    $("tries-list").hidden = lesson.tries.length < 2;
    $("tries-list").replaceChildren(...lesson.tries.map((one, i) => {
      const state = !one.transmitted ? "silent" : one.accepted ? "accepted" : "failed";
      const b = el("button", `Try ${one.number}: ${state}`);
      b.type = "button";
      b.setAttribute("aria-pressed", String(i === tryIndex));
      b.addEventListener("click", () => { tryIndex = i; draw(); $("tries-list").children[i].focus(); });
      return b;
    }));
  }

  // ------------------------------------------------------------------ one step
  function steps() {
    if (level !== "leadership") return lesson.chain.map((s) => ({ title: s.title, side: s.side, stages: [s] }));
    return Object.entries(GROUPS).map(([group, [title, speaker]]) => {
      const stages = lesson.chain.filter((s) => s.group === group);
      return { title, side: stages[0].side, stages, speaker };
    });
  }
  const isOn = (s) => !s.needs || lesson.inputs[s.needs];
  function describe(view) {
    if (view.kind === "text") return "";
    if (view.kind === "grid") return `${view.rows} tones by ${view.columns} time steps`;
    const what = { bits: "bit", points: "symbol", wave: "sample" }[view.kind];
    let text = count(view.count, what);
    if (view.kind === "bits" && view.bits.length < view.count) text += `, first ${view.bits.length} drawn`;
    if (view.kind === "points" && view.x.length < view.count) text += `, first ${view.x.length} drawn`;
    if (view.wrong !== undefined) text += `, ${view.wrong.toLocaleString("en-US")} wrong`;
    if (view.unknown) text += `, ${view.unknown.toLocaleString("en-US")} not received yet`;
    return text;
  }
  function viewNode(view, name, chars, top) {
    const box = el("div", undefined, "view");
    box.append(el("h3", name.charAt(0).toUpperCase() + name.slice(1)));
    if (view.kind === "text") {
      const text = el("div", undefined, "message");
      if (chars) showText(text, chars); else text.textContent = view.text;
      box.append(text);
      return box;
    }
    const canvas = el("canvas");
    canvas.setAttribute("role", "img");
    canvas.setAttribute("aria-label", `${name}: ${describe(view)}`);
    box.append(canvas, el("div", `${KINDS[view.kind]}${view.wrong ? ", crossed is wrong" : ""}${view.unknown ? ", a dot is not received yet" : ""}. ${describe(view)}.`, "muted"));
    canvas.draw = () => paint(canvas, view, top);
    return box;
  }
  function drawStep(focus) {
    const all = steps(), step = all[stepIndex], t = lesson.tries[tryIndex];
    const on = step.stages.filter(isOn), done = on.filter((s) => t.stages[s.id]);
    $("steps").replaceChildren(...all.map((one, i) => {
      const b = el("button");
      b.type = "button";
      b.setAttribute("aria-label", `Step ${i + 1}: ${one.title}`);
      if (i === stepIndex) b.setAttribute("aria-current", "step");
      if (!one.stages.some((s) => isOn(s) && t.stages[s.id])) b.classList.add("skipped");
      b.addEventListener("click", () => go(i));
      return b;
    }));
    const place = step.side === "channel" ? "between them" : `at the ${step.side === "transmitter" ? lesson.sender : lesson.receiver}`;
    $("kicker").textContent = `Step ${stepIndex + 1} of ${all.length}, ${place}`;
    $("step-title").textContent = step.title;
    $("where").textContent = `${stepIndex + 1} of ${all.length}: ${step.title}`;
    $("back").disabled = stepIndex === 0;
    $("next").disabled = stepIndex === all.length - 1;
    $("flow").replaceChildren(); $("words").replaceChildren(); $("facts").replaceChildren();

    let words = step.stages[0].words;
    if (!on.length) {
      const why = step.stages[0].needs === "repair" ? "Error repair is off, so this step is skipped." : "Spreading is off, so this step is skipped.";
      $("words").append(el("p", why, "verdict"));
    } else if (!done.length) {
      $("words").append(el("p", "This try never got here.", "verdict"));
      words = lesson.words.control_lost;
    } else {
      const first = done[0], last = done[done.length - 1];
      const before = t.stages[first.id].before, after = t.stages[last.id].after;
      const tops = [before, after].filter((v) => v.kind === "wave").flatMap((v) => [...v.high, ...v.low.map((x) => -x)]);
      const top = tops.length ? Math.max(...tops) : 0;
      const chars = last.id === "message" ? t.received : null;
      $("flow").append(viewNode(before, first.receives, null, top), el("div", "↓", "arrow"), viewNode(after, last.produces, chars, top));
      if (done.length < on.length) words = null;
    }
    if (level === "leadership") {
      if (done.length > 1) {
        const list = el("ol");
        for (const s of done) list.append(el("li", s.words.leadership));
        $("words").append(list);
      } else {
        $("words").append(el("p", (words || done[0].words).leadership));
      }
      const speaker = on.length && !done.length ? words : (done.find((s) => s.id === step.speaker) || done[0] || step.stages[0]).words;
      $("words").append(el("p", `${speaker.analogy} ${speaker.analogy_limit}`), el("p", speaker.trade_off, "muted"));
      if (on.length && done.length && done.length < on.length) $("words").append(el("p", lesson.words.control_lost.leadership));
    } else {
      $("words").append(el("p", words[level]));
      if (level === "sme" && step.stages[0].clause) $("words").append(el("p", `3GPP ${step.stages[0].clause}`, "muted"));
      if (done.length) {
        const facts = { ...t.stages[done[0].id].facts };
        if (done[0].id === "undo_matching") { // about this try alone, or with bits never sent; the caption counts what is drawn
          delete facts.wrong_bits_before_repair;
          delete facts.never_received;
        }
        for (const [name, value] of Object.entries(facts)) {
          const shown = name === "accepted" ? (value ? "Yes" : "No") : value.toLocaleString("en-US", { maximumFractionDigits: 3 });
          $("facts").append(el("dt", FACTS[name] || name), el("dd", shown));
        }
        if (level === "sme") $("facts").append(el("dt", "Computed by"), el("dd", done[0].source));
      }
    }
    if (stepIndex === 0 && lesson.inputs.uplink) $("words").append(el("p", lesson.words.uplink[level]));
    if (stepIndex === 0 && t.control) {
      const name = lesson.inputs.uplink ? "Permission to send" : "The note";
      const state = t.control.read ? "sent and read" : t.control.sent ? "sent, but lost on the way" : "not sent";
      $("words").append(el("p", `${name}: ${state}.`, `verdict ${t.control.read ? "good" : "bad"}`), el("p", lesson.words.control[level]));
    }
    repaint();
    if (focus) {
      $("step").scrollIntoView({ block: "start", behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
      $("step-title").focus({ preventScroll: true });
    }
  }
  function draw() { drawResult(); drawStep(false); }
  function go(i) { stepIndex = Math.max(0, Math.min(steps().length - 1, i)); drawStep(true); }

  // ------------------------------------------------------------------ drawing
  const COLOR = { on: "#7fd3cf", dim: "#355473", bad: "#f28b82", dark: "#09111b" };
  function repaint() { for (const c of $("flow").querySelectorAll("canvas")) c.draw(); }
  function paint(canvas, view, top) {
    const width = canvas.clientWidth || 300;
    const perRow = 32, cell = (width - 12) / perRow;
    const height = view.kind === "bits" ? Math.ceil(view.bits.length / perRow) * cell + 12 : view.kind === "points" ? Math.min(width, 240) : 150;
    const scale = window.devicePixelRatio || 1;
    canvas.style.height = `${height}px`;
    canvas.width = Math.round(width * scale); canvas.height = Math.round(height * scale);
    const g = canvas.getContext("2d");
    g.scale(scale, scale);
    if (view.kind === "bits") {
      const wrong = new Set(view.wrong_at || []);
      [...view.bits].forEach((bit, i) => {
        const x = 6 + (i % perRow) * cell, y = 6 + Math.floor(i / perRow) * cell, s = cell - 2;
        g.strokeStyle = g.fillStyle = wrong.has(i) ? COLOR.bad : bit === "?" ? COLOR.dim : COLOR.on;
        g.lineWidth = 1;
        if (bit === "1") g.fillRect(x, y, s, s);
        else if (bit === "0") g.strokeRect(x + .5, y + .5, s - 1, s - 1);
        else g.fillRect(x + s / 2 - 1, y + s / 2 - 1, 2, 2);
        if (wrong.has(i)) { // a cross as well as a colour
          g.strokeStyle = bit === "1" ? COLOR.dark : COLOR.bad; g.lineWidth = 1.5; g.beginPath();
          g.moveTo(x + 2, y + 2); g.lineTo(x + s - 2, y + s - 2); g.moveTo(x + s - 2, y + 2); g.lineTo(x + 2, y + s - 2); g.stroke();
        }
      });
    } else if (view.kind === "points") {
      const half = height / 2, unit = (half - 8) / 2;
      const clamp = (v) => Math.max(-2, Math.min(2, v));
      g.strokeStyle = COLOR.dim; g.lineWidth = 1; g.beginPath();
      g.moveTo(width / 2 - half + 8, half); g.lineTo(width / 2 + half - 8, half);
      g.moveTo(width / 2, 8); g.lineTo(width / 2, height - 8); g.stroke();
      g.fillStyle = COLOR.on; g.globalAlpha = .75;
      view.x.forEach((x, i) => { g.beginPath(); g.arc(width / 2 + clamp(x) * unit, half - clamp(view.y[i]) * unit, 2.5, 0, 7); g.fill(); });
    } else if (view.kind === "grid") {
      const w = (width - 12) / view.columns, h = (height - 12) / view.rows, most = Math.max(...view.size) || 1;
      g.fillStyle = COLOR.on;
      view.size.forEach((v, i) => {
        g.globalAlpha = .05 + .95 * v / most;
        g.fillRect(6 + (i % view.columns) * w, height - 6 - (Math.floor(i / view.columns) + 1) * h, Math.max(1, w - 1), h);
      });
    } else {
      const w = (width - 12) / view.high.length, mid = height / 2, unit = (mid - 6) / (top || 1);
      g.fillStyle = COLOR.on;
      view.high.forEach((v, i) => g.fillRect(6 + i * w, mid - v * unit, Math.max(1, w), Math.max(1, (v - view.low[i]) * unit)));
    }
  }

  // ------------------------------------------------------------------ events
  $("controls").addEventListener("submit", (e) => { e.preventDefault(); sentText = $("text").value; $("text").blur(); run(); });
  $("examples").addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) change(EXAMPLES[b.dataset.example]); });
  $("direction").addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) change({ uplink: b.dataset.uplink === "1" }); });
  $("signal").addEventListener("input", () => change({ signal_db: Number($("signal").value) }));
  $("tries").addEventListener("input", () => change({ tries: Number($("tries").value) }));
  $("repair").addEventListener("change", () => change({ repair: $("repair").checked }));
  $("spreading").addEventListener("change", () => change({ spreading: $("spreading").checked }));
  $("control").addEventListener("change", () => change({ control: $("control").value }));
  $("modulation").addEventListener("change", () => change({ modulation: $("modulation").value }));
  $("place").addEventListener("click", () => change({ seed: (params.seed + 1) % 10000 }));
  $("back").addEventListener("click", () => go(stepIndex - 1));
  $("next").addEventListener("click", () => go(stepIndex + 1));
  $("levels").addEventListener("click", (e) => {
    const b = e.target.closest("button");
    if (!b || b.dataset.level === level) return;
    const step = lesson && steps()[stepIndex], group = step && step.stages[0].group;
    level = b.dataset.level;
    for (const one of $("levels").children) one.setAttribute("aria-pressed", String(one === b));
    syncControls();
    if (!lesson) return;
    stepIndex = Math.max(0, steps().findIndex((one) => one.stages[0].group === group)); // stay in the same part of the journey
    draw();
  });
  let lastWidth = 0;
  new ResizeObserver(() => { const w = $("flow").clientWidth; if (lesson && w !== lastWidth) { lastWidth = w; repaint(); } }).observe($("flow"));
}());
