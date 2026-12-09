/* S³ Flight Studio — Browser 1v1 Arcade Dogfight & Air Rally
 *
 * Faithful browser port of the desktop Survey Flight Lab Air Rally & Arcade Dogfight
 * (chatterguru-radar-eccm-sandbox/src/eccm_sandbox/workbench/flight_rally.py):
 * - 1v1 Arcade Dogfight: first to 3 tags or higher score at 90 s; <= 300 m reach,
 *   1.0 s tag rocket flight, 4.0 s tag recharge, 1.5 s shield, 6.0 s shield recharge,
 *   computer AI with 2.0 s post-recharge opening and 0.55 s shield reaction.
 * - Air Rally: 3 parallel altitude gates at north 300/600/900 m (alt 610/620/600 m),
 *   55 m lane spacing, 35 s round limit, max(0, round(100 - dist_error)) per gate.
 * - Zero external network calls: self-contained 3D Canvas perspective renderer,
 *   cartoon tag sprites, North-up tactical radar, touch controls, and Gamepad API.
 */
(function () {
  "use strict";

  if (new URLSearchParams(window.location.search).get("embed") === "1") {
    document.body.classList.add("embed-mode");
  }

  // ---- Canonical constants matching flight_rally.py ----
  const GATES = Object.freeze([
    { north: 300, alt: 610 },
    { north: 600, alt: 620 },
    { north: 900, alt: 600 }
  ]);
  const LANE_SPACING_M = 55;
  const RALLY_LIMIT_S = 35;
  const DUEL_LIMIT_S = 90;
  const TAG_REACH_M = 300;
  const TAG_FLIGHT_S = 1.0;
  const TAG_COOLDOWN_S = 4.0;
  const SHIELD_DURATION_S = 1.5;
  const SHIELD_COOLDOWN_S = 6.0;
  const WIN_TAGS = 3;
  const AI_RECHARGE_BUFFER_S = 2.0;
  const AI_SHIELD_REACTION_S = 0.55;
  const GRAVITY = 9.81;

  // ---- DOM references ----
  const $ = (id) => document.getElementById(id);
  const canvas = $("ad-canvas");
  const ctx = canvas.getContext("2d");
  const modeSel = $("ad-mode");
  const viewSel = $("ad-view");
  const callsignIn = $("ad-callsign");
  const startBtn = $("ad-start");
  const resetBtn = $("ad-reset");
  const tagBtn = $("ad-tag");
  const shieldBtn = $("ad-shield");
  const tagCdBar = $("ad-tag-cd");
  const shieldCdBar = $("ad-shield-cd");
  const duelActionsEl = $("ad-duel-actions");
  const throttleIn = $("ad-throttle");
  const throttleOut = $("ad-throttle-val");
  const name0El = $("ad-name-0");
  const name1El = $("ad-name-1");
  const pts0El = $("ad-pts-0");
  const pts1El = $("ad-pts-1");
  const clockEl = $("ad-clock");
  const clockSubEl = $("ad-clock-sub");
  const bannerEl = $("ad-banner");
  const msgEl = $("ad-msg");
  const rangeEl = $("ad-range-readout");
  const helpEl = $("ad-help");
  const gpPillEl = $("ad-gp-pill");
  const invertYIn = $("ad-invert-y");
  const padButtons = [...document.querySelectorAll("[data-key]")];
  const controller = window.S3FlightGamepad ? window.S3FlightGamepad.createController() : null;
  let lastGpState = null;

  // ---- Cartoon tag rocket sprite (exact geometry from arcade_tag_sprite.js) ----
  function makeArcadeTagSprite(accent) {
    const c = document.createElement("canvas");
    c.width = 56;
    c.height = 80;
    const g = c.getContext("2d");
    g.strokeStyle = "#172541";
    g.lineWidth = 3;
    g.lineJoin = "round";
    function shape(path, fill) {
      const p = new Path2D(path);
      g.fillStyle = fill;
      g.fill(p);
      g.stroke(p);
    }
    shape("M20 51 Q16 65 28 77 Q39 66 36 51 Z", "#ffb14e");
    shape("M18 33 Q4 41 4 60 L21 54 L35 54 L52 60 Q52 42 38 33 Z", accent);
    shape("M28 3 Q46 17 38 51 Q28 59 18 51 Q10 18 28 3 Z", "#f4f5eb");
    shape("M17 21 Q21 8 28 3 Q35 8 39 21 Q28 16 17 21 Z", accent);
    g.beginPath();
    g.arc(28, 32, 6, 0, Math.PI * 2);
    g.fillStyle = "#476389";
    g.fill();
    g.stroke();
    return c;
  }
  const tagSprites = ["#6fe3cc", "#ffc06e"].map(makeArcadeTagSprite);

  function sanitizeCallsign(raw, fallback) {
    if (typeof raw !== "string") return fallback;
    const clean = raw.trim().replace(/[^A-Za-z0-9 _-]/g, "").slice(0, 18).trim();
    return clean || fallback;
  }

  function clamp(v, lo, hi) {
    return Math.max(lo, Math.min(hi, v));
  }

  function wrapAngleDeg(deg) {
    let a = ((deg + 180) % 360 + 360) % 360 - 180;
    return a;
  }

  // Procedural fictional valley elevation (m MSL): gentle canyon ridges around a flat central corridor
  function valleyHeightM(north, east) {
    const valleyFloor = 260;
    const wall = Math.pow(Math.min(Math.abs(east) / 680, 1.8), 2.1) * 190;
    const ridge = 36 * Math.sin(north * 0.0042) * Math.cos(east * 0.0051)
      + 22 * Math.cos((north - east) * 0.0029);
    return valleyFloor + wall + ridge;
  }

  function makeAircraft(seat, east, north, alt) {
    return {
      seat,
      north,
      east,
      alt,
      headingDeg: 0, // 0 = North (+N), 90 = East (+E)
      pitchDeg: 0,
      bankDeg: 0,
      speedMps: 42,
      trail: []
    };
  }

  // ---- Simulation State ----
  const sim = {
    mode: "duel-ai", // "duel-ai" | "duel-2p" | "rally-ai"
    view: "chase",   // "chase" | "map"
    playing: false,
    done: false,
    timeS: 0,
    names: ["Viper", "Computer"],
    pilots: [makeAircraft(0, 0, 0, 610), makeAircraft(1, LANE_SPACING_M, 0, 610)],
    prevPos: [{ north: 0, east: 0, alt: 610 }, { north: 0, east: LANE_SPACING_M, alt: 610 }],
    // Duel state (exact parity with ArcadeDuel)
    points: [0, 0],
    launchReady: [0, 0],
    shieldReady: [0, 0],
    shieldUntil: [0, 0],
    shots: [], // { seat, startedAt }
    closeEnough: true,
    rangeM: LANE_SPACING_M,
    message: "First to three tags wins.",
    result: "",
    // Air Rally state
    gateScores: [[], []],
    // Visual effects
    bursts: [] // { north, east, alt, color, t, maxT }
  };

  // ---- Input State ----
  const heldP1 = new Map();
  const heldP2 = new Map();
  const queuedActions = [new Set(), new Set()];

  function paintPadButtons() {
    const down = new Set(heldP1.values());
    for (const b of padButtons) {
      b.setAttribute("aria-pressed", String(down.has(b.dataset.key)));
    }
  }

  function clearInputs() {
    heldP1.clear();
    heldP2.clear();
    queuedActions[0].clear();
    queuedActions[1].clear();
    paintPadButtons();
  }

  function isDuelMode() {
    return sim.mode === "duel-ai" || sim.mode === "duel-2p";
  }

  function resetMatch(autoStart) {
    clearInputs();
    sim.playing = Boolean(autoStart);
    sim.done = false;
    sim.timeS = 0;
    const p1Name = sanitizeCallsign(callsignIn.value, "Viper");
    callsignIn.value = p1Name;
    sim.names = [p1Name, sim.mode === "duel-2p" ? "Pilot 2" : "Computer"];
    const startNorth = 0;
    const startEast1 = sim.mode === "rally-ai" ? LANE_SPACING_M : 65;
    sim.pilots = [
      makeAircraft(0, 0, startNorth, 610),
      makeAircraft(1, startEast1, sim.mode === "rally-ai" ? startNorth : startNorth + 35, 610)
    ];
    sim.prevPos = sim.pilots.map((p) => ({ north: p.north, east: p.east, alt: p.alt }));
    sim.points = [0, 0];
    sim.launchReady = [0, 0];
    sim.shieldReady = [0, 0];
    sim.shieldUntil = [0, 0];
    sim.shots = [];
    sim.bursts = [];
    sim.gateScores = [[], []];
    sim.result = "";
    sim.rangeM = dist3D(sim.pilots[0], sim.pilots[1]);
    sim.closeEnough = sim.rangeM <= TAG_REACH_M;
    sim.message = isDuelMode()
      ? (sim.playing ? "First to three tags wins!" : "First to three tags wins. Press Start Match to fly.")
      : (sim.playing ? "Fly north through all three green altitude gates!" : "Air Rally: 3 gates (610, 620, 600 m). Press Start Match.");
    updateModeUI();
    syncHud();
  }

  function updateModeUI() {
    const duel = isDuelMode();
    duelActionsEl.hidden = !duel;
    clockSubEl.textContent = duel ? "First to 3 tags" : "3-Gate Air Rally";
    if (sim.mode === "duel-2p") {
      helpEl.firstElementChild.innerHTML =
        "P1 (Teal): <kbd>W</kbd><kbd>A</kbd><kbd>S</kbd><kbd>D</kbd> / <strong>PS4</strong> · <kbd>F</kbd>/<strong>×</strong> Tag · <kbd>G</kbd>/<strong>○</strong> Shield &nbsp;|&nbsp; "
        + "P2 (Amber): <kbd>Arrows</kbd> · <kbd>Enter</kbd> Tag · <kbd>Shift</kbd> Shield &nbsp;|&nbsp; <kbd>V</kbd>/<strong>□</strong> View";
    } else if (duel) {
      helpEl.firstElementChild.innerHTML =
        "Fly: <kbd>Arrows</kbd>/<kbd>WASD</kbd>/<strong>PS4 L-Stick</strong> · Tag: <kbd>F</kbd>/<strong>×</strong> · Shield: <kbd>G</kbd>/<strong>○</strong> · Throttle: <strong>R2/L2</strong> · View: <kbd>V</kbd>/<strong>□</strong> · Pause: <kbd>Space</kbd>/<strong>Options</strong> · Rematch: <kbd>R</kbd>/<strong>Share</strong>";
    } else {
      helpEl.firstElementChild.innerHTML =
        "Air Rally: <kbd>Arrows</kbd>/<kbd>WASD</kbd>/<strong>PS4 L-Stick</strong> · Throttle: <strong>R2/L2</strong> or <strong>D-Pad</strong> · Gates: 610, 620, 600 m · View: <kbd>V</kbd>/<strong>□</strong> · Pause: <strong>Options</strong>";
    }
  }

  function dist3D(a, b) {
    return Math.hypot(a.north - b.north, a.east - b.east, a.alt - b.alt);
  }

  // ---- Flight Dynamics Step (smooth fixed-wing kinematics) ----
  function stepAircraft(ac, cmd, dt) {
    const targetBank = clamp(cmd.bank * 48, -52, 52);
    const targetPitch = clamp(cmd.pitch * 22, -22, 24);
    const bankAlpha = 1 - Math.exp(-5.5 * dt);
    const pitchAlpha = 1 - Math.exp(-5.0 * dt);
    ac.bankDeg += (targetBank - ac.bankDeg) * bankAlpha;
    ac.pitchDeg += (targetPitch - ac.pitchDeg) * pitchAlpha;

    const targetSpeed = 30 + clamp(cmd.throttle, 0.15, 1.0) * 32 - ac.pitchDeg * 0.35;
    ac.speedMps += (clamp(targetSpeed, 26, 68) - ac.speedMps) * (1 - Math.exp(-2.2 * dt));

    // Coordinated bank-to-turn yaw rate: omega = g * tan(bank) / V
    const bankRad = ac.bankDeg * Math.PI / 180;
    const pitchRad = ac.pitchDeg * Math.PI / 180;
    const turnRateDeg = (GRAVITY * Math.tan(bankRad) / Math.max(ac.speedMps, 20)) * (180 / Math.PI) * 1.45;
    ac.headingDeg = ((ac.headingDeg + turnRateDeg * dt) % 360 + 360) % 360;

    const hdgRad = ac.headingDeg * Math.PI / 180;
    const horizSpeed = ac.speedMps * Math.cos(pitchRad);
    ac.north += horizSpeed * Math.cos(hdgRad) * dt;
    ac.east += horizSpeed * Math.sin(hdgRad) * dt;
    ac.alt += ac.speedMps * Math.sin(pitchRad) * dt;

    // Valley floor & ceiling safety cushion (non-destructive arcade flight envelope)
    const floor = valleyHeightM(ac.north, ac.east) + 45;
    if (ac.alt < floor) {
      ac.alt = floor;
      if (ac.pitchDeg < 2) ac.pitchDeg = 2;
    } else if (ac.alt > 1250) {
      ac.alt = 1250;
      if (ac.pitchDeg > -2) ac.pitchDeg = -2;
    }

    // Soft valley perimeter turn-back in dogfight so both planes stay inside scenic canyon
    if (isDuelMode()) {
      const distFromCenter = Math.hypot(ac.east, ac.north - 1200);
      if (distFromCenter > 2200) {
        const pull = (distFromCenter - 2200) * 0.05 * dt;
        ac.east -= (ac.east / distFromCenter) * pull * 30;
        ac.north -= ((ac.north - 1200) / distFromCenter) * pull * 30;
      }
    }

    // Record ribbon trail every ~0.08 s
    if (!ac.trail.length || dist3D(ac, ac.trail[ac.trail.length - 1]) > 4.5) {
      ac.trail.push({ north: ac.north, east: ac.east, alt: ac.alt });
      if (ac.trail.length > 48) ac.trail.shift();
    }
  }

  // ---- Computer Autopilot ----
  function computeAiControls(ai, player) {
    if (sim.mode === "rally-ai") {
      const nextIdx = Math.min(sim.gateScores[1].length, GATES.length - 1);
      const gate = GATES[nextIdx];
      const altErr = gate.alt - ai.alt;
      const laneErr = LANE_SPACING_M - ai.east;
      const desiredHdg = clamp(laneErr * 0.45, -22, 22);
      const hdgErr = wrapAngleDeg(desiredHdg - ai.headingDeg);
      return {
        bank: clamp(hdgErr / 26, -0.75, 0.75),
        pitch: clamp(altErr / 32, -0.65, 0.65),
        throttle: 0.52
      };
    }

    // Dogfight AI: weave through the valley while keeping engaging range on the player
    const dN = player.north - ai.north;
    const dE = player.east - ai.east;
    const horizDist = Math.hypot(dN, dE);
    const bearingToPlayer = (Math.atan2(dE, dN) * 180 / Math.PI + 360) % 360;
    const weaveDeg = 28 * Math.sin(sim.timeS * 0.75) + 14 * Math.cos(sim.timeS * 0.35);

    // If too far (> 240 m), gently curve back toward player; if very close (< 90 m), weave away
    let desiredHdg;
    if (horizDist > 240) {
      desiredHdg = (bearingToPlayer + weaveDeg * 0.45 + 360) % 360;
    } else if (horizDist < 90) {
      desiredHdg = (bearingToPlayer + 115 * (Math.sin(sim.timeS * 0.5) >= 0 ? 1 : -1) + 360) % 360;
    } else {
      desiredHdg = (bearingToPlayer + weaveDeg + 360) % 360;
    }
    const hdgErr = wrapAngleDeg(desiredHdg - ai.headingDeg);
    const targetAlt = clamp(player.alt + 24 * Math.sin(sim.timeS * 0.55), 520, 760);
    const altErr = targetAlt - ai.alt;
    return {
      bank: clamp(hdgErr / 36, -0.82, 0.82),
      pitch: clamp(altErr / 42, -0.62, 0.62),
      throttle: horizDist > 260 ? 0.72 : 0.54
    };
  }

  function computeAiDuelActions() {
    const pressed = new Set();
    // Exact rules from flight_rally.py ArcadeDuel.computer_actions:
    if (sim.closeEnough && sim.timeS >= sim.launchReady[1] + AI_RECHARGE_BUFFER_S) {
      pressed.add("launch");
    }
    const incoming = sim.shots.find((s) => s.seat === 0);
    if (incoming && sim.timeS - incoming.startedAt >= AI_SHIELD_REACTION_S) {
      pressed.add("shield");
    }
    return pressed;
  }

  function pollGamepad(dt) {
    if (!controller) return null;
    const gp = controller.poll();
    lastGpState = gp;
    if (gpPillEl) {
      gpPillEl.textContent = gp.label;
      gpPillEl.classList.toggle("connected", gp.connected);
    }
    if (!gp.connected) return null;

    // Menu/global PS4 actions work even while paused or finished
    if (gp.pressed.options) {
      if (sim.done) resetMatch(true);
      else sim.playing = !sim.playing;
    }
    if (gp.pressed.share) {
      resetMatch(true);
    }
    if (gp.pressed.square) {
      sim.view = sim.view === "chase" ? "map" : "chase";
      viewSel.value = sim.view;
    }
    // Moving left stick or pressing Cross while idle starts the match seamlessly
    if (!sim.playing && !sim.done && (gp.pressed.cross || Math.abs(gp.bank) > 0.25 || Math.abs(gp.pitch) > 0.25)) {
      sim.playing = true;
    }
    if (sim.playing && isDuelMode()) {
      if (gp.pressed.cross) queuedActions[0].add("launch");
      if (gp.pressed.circle) queuedActions[0].add("shield");
    }
    // Analog R2/L2 triggers and D-Pad Up/Down / L1/R1 adjust throttle smoothly
    const thrRate = (gp.r2 - gp.l2) * 55 + gp.throttleStep * 36;
    if (sim.playing && Math.abs(thrRate) > 0.1) {
      const nextThr = clamp(Number(throttleIn.value) + thrRate * (dt || 0.016), 15, 100);
      throttleIn.value = String(Math.round(nextThr));
      throttleOut.textContent = `${throttleIn.value}%`;
    }
    return gp;
  }

  function readHumanCommand(seat, gpInput) {
    const down = new Set((seat === 0 ? heldP1 : heldP2).values());
    let bank = (down.has("right") ? 1 : 0) - (down.has("left") ? 1 : 0);
    let pitch = (down.has("up") ? 1 : 0) - (down.has("down") ? 1 : 0);
    if (seat === 0 && gpInput && gpInput.connected) {
      if (Math.abs(gpInput.bank) > Math.abs(bank)) bank = gpInput.bank;
      if (Math.abs(gpInput.pitch) > Math.abs(pitch)) pitch = gpInput.pitch;
    }
    const throttle = seat === 0 ? Number(throttleIn.value) / 100 : 0.55;
    return { bank, pitch, throttle };
  }

  // ---- Core Simulation Tick (deterministic, callable from tests) ----
  function stepSim(dt, gpOverride) {
    if (!sim.playing || sim.done) return;
    sim.timeS += dt;

    const gp = gpOverride !== undefined ? gpOverride : pollGamepad(dt);
    const cmd0 = readHumanCommand(0, gp);
    const cmd1 = sim.mode === "duel-2p"
      ? readHumanCommand(1, null)
      : computeAiControls(sim.pilots[1], sim.pilots[0]);

    sim.prevPos = sim.pilots.map((p) => ({ north: p.north, east: p.east, alt: p.alt }));
    stepAircraft(sim.pilots[0], cmd0, dt);
    stepAircraft(sim.pilots[1], cmd1, dt);

    sim.rangeM = dist3D(sim.pilots[0], sim.pilots[1]);
    sim.closeEnough = sim.rangeM <= TAG_REACH_M;

    // Decay bursts
    for (let i = sim.bursts.length - 1; i >= 0; i--) {
      sim.bursts[i].t += dt;
      if (sim.bursts[i].t >= sim.bursts[i].maxT) sim.bursts.splice(i, 1);
    }

    if (isDuelMode()) {
      const actions0 = new Set(queuedActions[0]);
      const actions1 = sim.mode === "duel-2p" ? new Set(queuedActions[1]) : computeAiDuelActions();
      queuedActions[0].clear();
      queuedActions[1].clear();
      const acts = [actions0, actions1];

      for (let seat = 0; seat < 2; seat++) {
        if (acts[seat].has("shield") && sim.timeS >= sim.shieldReady[seat]) {
          sim.shieldUntil[seat] = sim.timeS + SHIELD_DURATION_S;
          sim.shieldReady[seat] = sim.timeS + SHIELD_COOLDOWN_S;
          sim.message = `${sim.names[seat]} raised shield!`;
          if (seat === 0 && controller) controller.rumble(90, 0.25, 0.15);
        }
        if (acts[seat].has("launch") && sim.timeS >= sim.launchReady[seat] && sim.closeEnough) {
          if (!sim.shots.some((s) => s.seat === seat)) {
            sim.shots.push({ seat, startedAt: sim.timeS });
            sim.launchReady[seat] = sim.timeS + TAG_COOLDOWN_S;
            sim.message = `${sim.names[seat]} launched a tag!`;
            if (seat === 0 && controller) controller.rumble(110, 0.45, 0.2);
          }
        }
      }

      for (let i = sim.shots.length - 1; i >= 0; i--) {
        const shot = sim.shots[i];
        if (sim.timeS - shot.startedAt < TAG_FLIGHT_S) continue;
        sim.shots.splice(i, 1);
        const defender = 1 - shot.seat;
        const defPos = sim.pilots[defender];
        if (!sim.closeEnough) {
          sim.message = "Miss · aircraft apart (>300 m)";
        } else if (sim.timeS < sim.shieldUntil[defender]) {
          sim.message = `${sim.names[defender]} blocked the tag!`;
          sim.bursts.push({ north: defPos.north, east: defPos.east, alt: defPos.alt, color: "#7be6ff", t: 0, maxT: 0.6 });
          if (controller) controller.rumble(140, 0.35, 0.35);
        } else {
          sim.points[shot.seat] += 1;
          sim.message = `${sim.names[shot.seat]} tagged ${sim.names[defender]}!`;
          sim.bursts.push({
            north: defPos.north,
            east: defPos.east,
            alt: defPos.alt,
            color: shot.seat === 0 ? "#6fe3cc" : "#ffc06e",
            t: 0,
            maxT: 0.75
          });
          if (controller) controller.rumble(220, 0.65, 0.55);
        }
      }

      if (Math.max(sim.points[0], sim.points[1]) >= WIN_TAGS || sim.timeS >= DUEL_LIMIT_S) {
        sim.done = true;
        sim.playing = false;
        const [a, b] = sim.points;
        if (a === b) {
          sim.result = `Draw · ${a} each`;
        } else {
          const winner = a > b ? sim.names[0] : sim.names[1];
          sim.result = `${winner} wins · ${a} to ${b}`;
        }
        sim.message = `${sim.result} — press Rematch (R) to fly again.`;
      }
    } else {
      // Air Rally gate crossing (exact parity with flight_rally.py)
      for (let seat = 0; seat < 2; seat++) {
        const start = sim.prevPos[seat];
        const end = sim.pilots[seat];
        const scores = sim.gateScores[seat];
        while (scores.length < GATES.length) {
          const g = GATES[scores.length];
          if (!(start.north < g.north && g.north <= end.north)) break;
          const frac = (g.north - start.north) / Math.max(end.north - start.north, 1e-6);
          const eastAt = start.east + frac * (end.east - start.east);
          const altAt = start.alt + frac * (end.alt - start.alt);
          const err = Math.hypot(eastAt - seat * LANE_SPACING_M, altAt - g.alt);
          const pts = Math.max(0, Math.round(100 - err));
          scores.push(pts);
          sim.points[seat] = scores.reduce((s, v) => s + v, 0);
          sim.message = `${sim.names[seat]} cleared Gate ${scores.length} (+${pts} pts)`;
          sim.bursts.push({ north: g.north, east: seat * LANE_SPACING_M, alt: g.alt, color: "#5be095", t: 0, maxT: 0.7 });
        }
      }
      if (sim.timeS >= RALLY_LIMIT_S || (sim.gateScores[0].length === GATES.length && sim.gateScores[1].length === GATES.length)) {
        sim.done = true;
        sim.playing = false;
        const [a, b] = sim.points;
        sim.result = a === b
          ? `Tie · ${a} each`
          : `${a > b ? sim.names[0] : sim.names[1]} wins Air Rally · ${a} to ${b}`;
        sim.message = `${sim.result} — press Rematch (R) to race again.`;
      }
    }
  }

  // ---- HUD & DOM Sync ----
  function syncHud() {
    name0El.textContent = sim.names[0];
    name1El.textContent = sim.names[1];
    pts0El.textContent = String(sim.points[0]);
    pts1El.textContent = String(sim.points[1]);
    const limit = isDuelMode() ? DUEL_LIMIT_S : RALLY_LIMIT_S;
    const rem = Math.max(0, limit - sim.timeS);
    clockEl.textContent = `${Math.ceil(rem)} s`;
    startBtn.textContent = sim.done ? "Rematch" : (sim.playing ? "Pause" : (sim.timeS > 0 ? "Resume" : "Start Match"));

    const incomingToP1 = sim.shots.some((s) => s.seat === 1);
    const p0 = sim.pilots[0];
    if (isDuelMode()) {
      const cue = incomingToP1
        ? "INCOMING TAG — PRESS G TO SHIELD!"
        : (sim.done ? sim.message : (sim.closeEnough ? sim.message : `${sim.message} · Fly within 300 m to tag`));
      msgEl.textContent = cue;
      rangeEl.textContent = `Range ${Math.round(sim.rangeM)} m ${sim.closeEnough ? "(IN REACH)" : "(>300 m)"} · Alt ${Math.round(p0.alt)} m · ${Math.round(p0.speedMps * 1.944)} kt`;
    } else {
      const nextGate = GATES[sim.gateScores[0].length];
      msgEl.textContent = sim.message;
      rangeEl.textContent = nextGate
        ? `Next Gate ${sim.gateScores[0].length + 1}: ${nextGate.alt} m alt · ${Math.max(0, Math.round(nextGate.north - p0.north))} m ahead · Lane offset ${Math.round(p0.east)} m`
        : `All 3 gates crossed · Alt ${Math.round(p0.alt)} m`;
    }

    bannerEl.className = "ad-banner" + (sim.done ? " win" : (incomingToP1 ? " alert" : ""));

    const tagWait = Math.max(0, sim.launchReady[0] - sim.timeS);
    const shieldWait = Math.max(0, sim.shieldReady[0] - sim.timeS);
    tagBtn.disabled = !sim.playing || !isDuelMode() || tagWait > 0 || !sim.closeEnough;
    shieldBtn.disabled = !sim.playing || !isDuelMode() || shieldWait > 0;
    tagBtn.textContent = tagWait > 0 ? `Tag (${tagWait.toFixed(1)}s)` : "Launch Tag (F)";
    shieldBtn.textContent = sim.timeS < sim.shieldUntil[0]
      ? "Shield ACTIVE"
      : (shieldWait > 0 ? `Shield (${shieldWait.toFixed(1)}s)` : "Shield (G)");
    tagCdBar.style.width = `${Math.round(clamp(1 - tagWait / TAG_COOLDOWN_S, 0, 1) * 100)}%`;
    shieldCdBar.style.width = `${Math.round(clamp(1 - shieldWait / SHIELD_COOLDOWN_S, 0, 1) * 100)}%`;
  }

  // ---- 3D Perspective Camera Helpers ----
  function makeCamera(ac) {
    const hdg = ac.headingDeg * Math.PI / 180;
    const pitch = ac.pitchDeg * Math.PI / 180 * 0.45;
    const fwd = [Math.sin(hdg) * Math.cos(pitch), Math.cos(hdg) * Math.cos(pitch), Math.sin(pitch)];
    const right = [Math.cos(hdg), -Math.sin(hdg), 0];
    const up = [
      right[1] * fwd[2] - right[2] * fwd[1],
      right[2] * fwd[0] - right[0] * fwd[2],
      right[0] * fwd[1] - right[1] * fwd[0]
    ];
    // Chase camera sits 26 m behind and 8.5 m above the player aircraft
    const pos = [
      ac.east - fwd[0] * 26 + up[0] * 8.5,
      ac.north - fwd[1] * 26 + up[1] * 8.5,
      ac.alt - fwd[2] * 26 + up[2] * 8.5
    ];
    return { pos, fwd, right, up, hdgDeg: ac.headingDeg, pitchDeg: ac.pitchDeg, bankDeg: ac.bankDeg };
  }

  function projectPoint(cam, east, north, alt, w, h) {
    const dx = east - cam.pos[0];
    const dy = north - cam.pos[1];
    const dz = alt - cam.pos[2];
    const z = dx * cam.fwd[0] + dy * cam.fwd[1] + dz * cam.fwd[2];
    if (z <= 2.0) return null;
    const x = dx * cam.right[0] + dy * cam.right[1] + dz * cam.right[2];
    const y = dx * cam.up[0] + dy * cam.up[1] + dz * cam.up[2];
    const focal = Math.min(w, h) * 0.92;
    return { sx: w * 0.5 + (x / z) * focal, sy: h * 0.52 - (y / z) * focal, z, scale: focal / z };
  }

  // Local aircraft vertex -> world (east, north, alt)
  function aircraftLocalToWorld(ac, lx, ly, lz) {
    const bank = ac.bankDeg * Math.PI / 180;
    const pitch = ac.pitchDeg * Math.PI / 180;
    const hdg = ac.headingDeg * Math.PI / 180;
    // Roll around forward (+y)
    const x1 = lx * Math.cos(bank) - lz * Math.sin(bank);
    const z1 = lx * Math.sin(bank) + lz * Math.cos(bank);
    const y1 = ly;
    // Pitch around right (+x)
    const y2 = y1 * Math.cos(pitch) - z1 * Math.sin(pitch);
    const z2 = y1 * Math.sin(pitch) + z1 * Math.cos(pitch);
    const x2 = x1;
    // Heading around up (+z): 0 = +North (+y), 90 = +East (+x)
    const we = x2 * Math.cos(hdg) + y2 * Math.sin(hdg);
    const wn = -x2 * Math.sin(hdg) + y2 * Math.cos(hdg);
    return [ac.east + we, ac.north + wn, ac.alt + z2];
  }

  function draw3DAircraft(cam, ac, color, w, h) {
    const S = 1.35; // scale factor in metres for crisp visibility
    const to2d = (lx, ly, lz) => {
      const [e, n, a] = aircraftLocalToWorld(ac, lx * S, ly * S, lz * S);
      return projectPoint(cam, e, n, a, w, h);
    };

    // Contrail ribbon
    if (ac.trail.length > 2) {
      ctx.save();
      ctx.strokeStyle = ac.seat === 0 ? "rgba(111, 227, 204, 0.42)" : "rgba(255, 192, 110, 0.48)";
      ctx.lineWidth = 2;
      ctx.beginPath();
      let started = false;
      for (const pt of ac.trail) {
        const p = projectPoint(cam, pt.east, pt.north, pt.alt, w, h);
        if (!p) { started = false; continue; }
        if (!started) { ctx.moveTo(p.sx, p.sy); started = true; }
        else ctx.lineTo(p.sx, p.sy);
      }
      ctx.stroke();
      ctx.restore();
    }

    const nose = to2d(0, 6.2, 0);
    const tail = to2d(0, -5.2, 0.2);
    const wingL = to2d(-6.2, -1.8, -0.2);
    const wingR = to2d(6.2, -1.8, -0.2);
    const midL = to2d(-1.1, 1.4, 0.1);
    const midR = to2d(1.1, 1.4, 0.1);
    const stabL = to2d(-2.5, -4.9, 0.2);
    const stabR = to2d(2.5, -4.9, 0.2);
    const finTop = to2d(0, -4.6, 2.3);
    const finBase = to2d(0, -2.5, 0.3);
    const canopy = to2d(0, 2.4, 0.9);
    const center = projectPoint(cam, ac.east, ac.north, ac.alt, w, h);
    if (!nose || !tail || !wingL || !wingR || !center) return center;

    // Wings
    ctx.save();
    ctx.fillStyle = color;
    ctx.strokeStyle = "#0b1927";
    ctx.lineWidth = Math.max(1, Math.min(2.2, center.scale * 0.08));
    ctx.beginPath();
    ctx.moveTo(nose.sx, nose.sy);
    ctx.lineTo(wingR.sx, wingR.sy);
    ctx.lineTo(tail.sx, tail.sy);
    ctx.lineTo(wingL.sx, wingL.sy);
    ctx.closePath();
    ctx.fill();
    ctx.stroke();

    // Tailplane
    if (stabL && stabR) {
      ctx.beginPath();
      ctx.moveTo(tail.sx, tail.sy);
      ctx.lineTo(stabR.sx, stabR.sy);
      ctx.lineTo(stabL.sx, stabL.sy);
      ctx.closePath();
      ctx.fill();
      ctx.stroke();
    }

    // Fuselage highlight
    if (midL && midR) {
      ctx.fillStyle = "#f2f7fa";
      ctx.beginPath();
      ctx.moveTo(nose.sx, nose.sy);
      ctx.lineTo(midR.sx, midR.sy);
      ctx.lineTo(tail.sx, tail.sy);
      ctx.lineTo(midL.sx, midL.sy);
      ctx.closePath();
      ctx.fill();
    }

    // Vertical tailfin
    if (finTop && finBase) {
      ctx.fillStyle = color;
      ctx.beginPath();
      ctx.moveTo(finBase.sx, finBase.sy);
      ctx.lineTo(finTop.sx, finTop.sy);
      ctx.lineTo(tail.sx, tail.sy);
      ctx.closePath();
      ctx.fill();
      ctx.stroke();
    }

    // Canopy glint
    if (canopy) {
      ctx.fillStyle = "#1d3954";
      ctx.beginPath();
      ctx.arc(canopy.sx, canopy.sy, Math.max(2, center.scale * 0.55), 0, Math.PI * 2);
      ctx.fill();
    }

    // Engine glow
    ctx.fillStyle = "#ffb85c";
    ctx.beginPath();
    ctx.arc(tail.sx, tail.sy, Math.max(1.8, center.scale * 0.42), 0, Math.PI * 2);
    ctx.fill();

    // Shield bubble if active
    if (sim.timeS < sim.shieldUntil[ac.seat]) {
      const r = Math.max(18, Math.min(85, center.scale * 8.5));
      ctx.strokeStyle = "rgba(123, 230, 255, 0.92)";
      ctx.fillStyle = "rgba(123, 230, 255, 0.16)";
      ctx.lineWidth = 2.5;
      ctx.beginPath();
      ctx.arc(center.sx, center.sy, r, 0, Math.PI * 2);
      ctx.fill();
      ctx.stroke();
    }
    ctx.restore();
    return center;
  }

  function draw3DChase(w, h) {
    const p0 = sim.pilots[0];
    const p1 = sim.pilots[1];
    const cam = makeCamera(p0);

    // 1. Sky + Horizon backdrop (pitch-aware)
    const horizY = clamp(h * 0.52 + cam.pitchDeg * 4.5, h * 0.12, h * 0.88);
    const skyGrad = ctx.createLinearGradient(0, 0, 0, horizY);
    skyGrad.addColorStop(0, "#0a1c34");
    skyGrad.addColorStop(0.55, "#19436b");
    skyGrad.addColorStop(1, "#5f93b0");
    ctx.fillStyle = skyGrad;
    ctx.fillRect(0, 0, w, horizY);

    const gndGrad = ctx.createLinearGradient(0, horizY, 0, h);
    gndGrad.addColorStop(0, "#243b3e");
    gndGrad.addColorStop(0.4, "#182c31");
    gndGrad.addColorStop(1, "#0d1a21");
    ctx.fillStyle = gndGrad;
    ctx.fillRect(0, horizY, w, h - horizY);

    // Distant horizon mountain silhouette
    ctx.fillStyle = "rgba(24, 46, 62, 0.72)";
    ctx.beginPath();
    ctx.moveTo(0, horizY);
    for (let sx = 0; sx <= w; sx += 18) {
      const ang = (cam.hdgDeg + (sx - w * 0.5) * 0.08) * Math.PI / 180;
      const peak = Math.sin(ang * 3) * 14 + Math.cos(ang * 7) * 9 + 18;
      ctx.lineTo(sx, horizY - Math.max(2, peak));
    }
    ctx.lineTo(w, horizY);
    ctx.closePath();
    ctx.fill();

    // 2. Perspective-projected valley terrain grid around player
    const gridStep = 120;
    const baseE = Math.floor(p0.east / gridStep) * gridStep;
    const baseN = Math.floor(p0.north / gridStep) * gridStep;
    ctx.save();
    ctx.strokeStyle = "rgba(111, 227, 204, 0.14)";
    ctx.lineWidth = 1;
    for (let i = -7; i <= 7; i++) {
      // North-south lines
      const e = baseE + i * gridStep;
      ctx.beginPath();
      let started = false;
      for (let j = -2; j <= 14; j++) {
        const n = baseN + j * gridStep;
        const pr = projectPoint(cam, e, n, valleyHeightM(n, e), w, h);
        if (!pr) { started = false; continue; }
        if (!started) { ctx.moveTo(pr.sx, pr.sy); started = true; }
        else ctx.lineTo(pr.sx, pr.sy);
      }
      ctx.stroke();

      // East-west lines
      const n2 = baseN + (i + 5) * gridStep;
      ctx.beginPath();
      started = false;
      for (let k = -7; k <= 7; k++) {
        const e2 = baseE + k * gridStep;
        const pr = projectPoint(cam, e2, n2, valleyHeightM(n2, e2), w, h);
        if (!pr) { started = false; continue; }
        if (!started) { ctx.moveTo(pr.sx, pr.sy); started = true; }
        else ctx.lineTo(pr.sx, pr.sy);
      }
      ctx.stroke();
    }
    ctx.restore();

    // 3. Air Rally floating 3D green rings
    if (!isDuelMode()) {
      for (let gi = 0; gi < GATES.length; gi++) {
        const gate = GATES[gi];
        for (const laneSeat of [0, 1]) {
          const laneE = laneSeat * LANE_SPACING_M;
          const radius = 20;
          ctx.save();
          const cleared = sim.gateScores[laneSeat].length > gi;
          ctx.strokeStyle = cleared ? "rgba(111,227,204,0.35)" : (laneSeat === 0 ? "#5be095" : "#ffc06e");
          ctx.lineWidth = laneSeat === 0 ? 3.2 : 2;
          ctx.beginPath();
          let ok = false;
          for (let s = 0; s <= 24; s++) {
            const th = (s / 24) * Math.PI * 2;
            const pr = projectPoint(cam, laneE + Math.cos(th) * radius, gate.north, gate.alt + Math.sin(th) * radius, w, h);
            if (!pr) { ok = false; continue; }
            if (!ok) { ctx.moveTo(pr.sx, pr.sy); ok = true; }
            else ctx.lineTo(pr.sx, pr.sy);
          }
          ctx.stroke();
          const lbl = projectPoint(cam, laneE, gate.north, gate.alt + radius + 12, w, h);
          if (lbl && laneSeat === 0) {
            ctx.fillStyle = "#d8ffe8";
            ctx.font = "bold 12px system-ui, sans-serif";
            ctx.textAlign = "center";
            ctx.fillText(`GATE ${gi + 1} · ${gate.alt} m`, lbl.sx, lbl.sy);
          }
          ctx.restore();
        }
      }
    }

    // 4. Draw rival aircraft + player aircraft (back-to-front by camera depth)
    const p1Proj = draw3DAircraft(cam, p1, "#ffc06e", w, h);
    draw3DAircraft(cam, p0, "#6fe3cc", w, h);

    // 5. Animated 3D tag rockets in flight
    for (const shot of sim.shots) {
      const a = sim.pilots[shot.seat];
      const b = sim.pilots[1 - shot.seat];
      const t = clamp((sim.timeS - shot.startedAt) / TAG_FLIGHT_S, 0, 1);
      const re = a.east + (b.east - a.east) * t;
      const rn = a.north + (b.north - a.north) * t;
      const ra = a.alt + (b.alt - a.alt) * t;
      const pr = projectPoint(cam, re, rn, ra, w, h);
      const pa = projectPoint(cam, a.east, a.north, a.alt, w, h);
      if (pr) {
        ctx.save();
        if (pa) {
          ctx.strokeStyle = shot.seat === 0 ? "rgba(111, 227, 204, 0.7)" : "rgba(255, 192, 110, 0.85)";
          ctx.lineWidth = 2.5;
          ctx.beginPath();
          ctx.moveTo(pa.sx, pa.sy);
          ctx.lineTo(pr.sx, pr.sy);
          ctx.stroke();
        }
        const sz = clamp(pr.scale * 4.5, 18, 42);
        ctx.translate(pr.sx, pr.sy);
        if (pa) ctx.rotate(Math.atan2(pr.sx - pa.sx, pa.sy - pr.sy));
        ctx.drawImage(tagSprites[shot.seat], -sz * 0.35, -sz * 0.5, sz * 0.7, sz);
        ctx.restore();
      }
    }

    // 6. Impact / shield bursts
    for (const b of sim.bursts) {
      const pr = projectPoint(cam, b.east, b.north, b.alt, w, h);
      if (!pr) continue;
      const f = b.t / b.maxT;
      ctx.save();
      ctx.strokeStyle = b.color;
      ctx.globalAlpha = Math.max(0, 1 - f);
      ctx.lineWidth = 3;
      ctx.beginPath();
      ctx.arc(pr.sx, pr.sy, 10 + f * 52, 0, Math.PI * 2);
      ctx.stroke();
      ctx.restore();
    }

    // 7. Target diamond or off-screen directional pointer for rival
    if (isDuelMode()) {
      ctx.save();
      const inReachColor = sim.closeEnough ? "#6fe3cc" : "#ffc06e";
      if (p1Proj && p1Proj.sx >= 16 && p1Proj.sx <= w - 16 && p1Proj.sy >= 16 && p1Proj.sy <= h - 16) {
        ctx.strokeStyle = inReachColor;
        ctx.lineWidth = 2;
        ctx.beginPath();
        ctx.moveTo(p1Proj.sx, p1Proj.sy - 14);
        ctx.lineTo(p1Proj.sx + 14, p1Proj.sy);
        ctx.lineTo(p1Proj.sx, p1Proj.sy + 14);
        ctx.lineTo(p1Proj.sx - 14, p1Proj.sy);
        ctx.closePath();
        ctx.stroke();
        ctx.fillStyle = inReachColor;
        ctx.font = "600 12px ui-monospace, monospace";
        ctx.textAlign = "center";
        ctx.fillText(`${sim.names[1]} · ${Math.round(sim.rangeM)} m`, p1Proj.sx, p1Proj.sy - 20);
      } else {
        // Off-screen directional arrow around HUD perimeter
        const dE = p1.east - p0.east;
        const dN = p1.north - p0.north;
        const relBearing = wrapAngleDeg((Math.atan2(dE, dN) * 180 / Math.PI) - p0.headingDeg);
        const rad = relBearing * Math.PI / 180;
        const ax = clamp(w * 0.5 + Math.sin(rad) * (w * 0.42), 34, w - 34);
        const ay = clamp(h * 0.5 - Math.cos(rad) * (h * 0.38), 34, h - 34);
        ctx.translate(ax, ay);
        ctx.rotate(rad);
        ctx.fillStyle = inReachColor;
        ctx.beginPath();
        ctx.moveTo(0, -10);
        ctx.lineTo(8, 8);
        ctx.lineTo(0, 4);
        ctx.lineTo(-8, 8);
        ctx.closePath();
        ctx.fill();
        ctx.rotate(-rad);
        ctx.font = "600 11px ui-monospace, monospace";
        ctx.textAlign = "center";
        ctx.fillText(`${Math.round(sim.rangeM)} m`, 0, 20);
      }
      ctx.restore();
    }

    // 8. Glass HUD (attitude center reticle + heading + speed/alt)
    ctx.save();
    ctx.strokeStyle = "rgba(111, 227, 204, 0.65)";
    ctx.lineWidth = 1.6;
    const cx = w * 0.5;
    const cy = h * 0.52;
    ctx.beginPath();
    ctx.moveTo(cx - 24, cy); ctx.lineTo(cx - 8, cy);
    ctx.moveTo(cx + 8, cy); ctx.lineTo(cx + 24, cy);
    ctx.moveTo(cx, cy - 8); ctx.lineTo(cx, cy - 16);
    ctx.stroke();

    // Left / right HUD tapes
    ctx.fillStyle = "rgba(8, 19, 30, 0.58)";
    ctx.fillRect(10, 10, 128, 56);
    ctx.strokeStyle = "rgba(111, 227, 204, 0.35)";
    ctx.strokeRect(10, 10, 128, 56);
    ctx.fillStyle = "#e8f5f8";
    ctx.font = "600 12px ui-monospace, monospace";
    ctx.textAlign = "left";
    ctx.fillText(`HDG ${String(Math.round(p0.headingDeg)).padStart(3, "0")}°`, 18, 28);
    ctx.fillText(`ALT ${Math.round(p0.alt)} m`, 18, 44);
    ctx.fillText(`SPD ${Math.round(p0.speedMps * 1.944)} kt · BNK ${Math.round(p0.bankDeg)}°`, 18, 60);

    // Corner North-Up Tactical Mini-Radar
    const mapSize = Math.min(148, Math.max(106, Math.round(Math.min(w, h) * 0.28)));
    drawArenaMapRegion(w - mapSize - 10, 10, mapSize, mapSize, true);
    ctx.restore();
  }

  function drawArenaMapRegion(ox, oy, rw, rh, compact) {
    ctx.save();
    ctx.beginPath();
    ctx.rect(ox, oy, rw, rh);
    ctx.clip();
    ctx.fillStyle = compact ? "rgba(9, 24, 38, 0.84)" : "#102536";
    ctx.fillRect(ox, oy, rw, rh);
    ctx.strokeStyle = compact ? "rgba(111, 227, 204, 0.45)" : "#2c4c68";
    ctx.lineWidth = 1.5;
    ctx.strokeRect(ox + 0.5, oy + 0.5, rw - 1, rh - 1);

    const p0 = sim.pilots[0];
    const p1 = sim.pilots[1];
    let centerE, centerN, scale;
    if (isDuelMode()) {
      centerE = (p0.east + p1.east) * 0.5;
      centerN = (p0.north + p1.north) * 0.5;
      const span = Math.max(compact ? 420 : 380, Math.abs(p0.east - p1.east) + 180, Math.abs(p0.north - p1.north) + 180);
      scale = (Math.min(rw, rh) - (compact ? 28 : 70)) / span;
    } else {
      centerE = LANE_SPACING_M * 0.5;
      centerN = 450;
      scale = Math.min((rw - 48) / 260, (rh - 36) / 1100);
    }

    const mx = (e) => ox + rw * 0.5 + (e - centerE) * scale;
    const my = (n) => oy + rh * 0.5 - (n - centerN) * scale;

    // 300 m tag reach ring around player in duel mode
    if (isDuelMode()) {
      ctx.strokeStyle = sim.closeEnough ? "rgba(111, 227, 204, 0.32)" : "rgba(255, 192, 110, 0.25)";
      ctx.setLineDash([4, 4]);
      ctx.beginPath();
      ctx.arc(mx(p0.east), my(p0.north), TAG_REACH_M * scale, 0, Math.PI * 2);
      ctx.stroke();
      ctx.setLineDash([]);
    } else {
      // Air Rally gate lines
      for (let i = 0; i < GATES.length; i++) {
        const g = GATES[i];
        const yy = my(g.north);
        ctx.strokeStyle = "#486b82";
        ctx.beginPath();
        ctx.moveTo(ox + 8, yy);
        ctx.lineTo(ox + rw - 8, yy);
        ctx.stroke();
        ctx.fillStyle = "#cde3ed";
        ctx.font = compact ? "10px system-ui" : "12px system-ui";
        ctx.fillText(`G${i + 1} · ${g.alt}m`, ox + 8, yy - 4);
        for (const lane of [0, LANE_SPACING_M]) {
          ctx.strokeStyle = lane === 0 ? "#5be095" : "#ffc06e";
          ctx.strokeRect(mx(lane) - 6, yy - 4, 12, 8);
        }
      }
    }

    // Trails + aircraft icons
    sim.pilots.forEach((p, idx) => {
      const col = idx === 0 ? "#6fe3cc" : "#ffc06e";
      if (p.trail.length > 1) {
        ctx.strokeStyle = idx === 0 ? "rgba(111,227,204,0.4)" : "rgba(255,192,110,0.4)";
        ctx.lineWidth = 1.4;
        ctx.beginPath();
        p.trail.forEach((pt, ti) => {
          if (ti === 0) ctx.moveTo(mx(pt.east), my(pt.north));
          else ctx.lineTo(mx(pt.east), my(pt.north));
        });
        ctx.stroke();
      }
      const px = mx(p.east);
      const py = my(p.north);
      if (sim.timeS < sim.shieldUntil[idx]) {
        ctx.strokeStyle = "#7be6ff";
        ctx.lineWidth = 2;
        ctx.beginPath();
        ctx.arc(px, py, compact ? 11 : 16, 0, Math.PI * 2);
        ctx.stroke();
      }
      ctx.save();
      ctx.translate(px, py);
      ctx.rotate(p.headingDeg * Math.PI / 180);
      ctx.fillStyle = col;
      const sz = compact ? 6.5 : 10;
      ctx.beginPath();
      ctx.moveTo(0, -sz);
      ctx.lineTo(sz * 0.72, sz * 0.85);
      ctx.lineTo(0, sz * 0.42);
      ctx.lineTo(-sz * 0.72, sz * 0.85);
      ctx.closePath();
      ctx.fill();
      ctx.restore();
      if (!compact) {
        ctx.fillStyle = "#eef4f8";
        ctx.font = "600 12px system-ui, sans-serif";
        ctx.fillText(`${sim.names[idx]} (${Math.round(p.alt)} m)`, px + 11, py - 8);
      }
    });

    // Tag rockets on map
    for (const shot of sim.shots) {
      const a = sim.pilots[shot.seat];
      const b = sim.pilots[1 - shot.seat];
      const t = clamp((sim.timeS - shot.startedAt) / TAG_FLIGHT_S, 0, 1);
      const px = mx(a.east + (b.east - a.east) * t);
      const py = my(a.north + (b.north - a.north) * t);
      ctx.save();
      ctx.translate(px, py);
      ctx.rotate(Math.atan2(mx(b.east) - mx(a.east), my(a.north) - my(b.north)));
      const s = compact ? 10 : 16;
      ctx.drawImage(tagSprites[shot.seat], -s * 0.35, -s * 0.5, s * 0.7, s);
      ctx.restore();
    }

    ctx.fillStyle = "#9ab2c7";
    ctx.font = compact ? "bold 10px system-ui" : "bold 13px system-ui";
    ctx.fillText("↑ N", ox + 7, oy + (compact ? 14 : 20));
    ctx.restore();
  }

  function renderFrame() {
    const w = canvas.clientWidth || 640;
    const h = canvas.clientHeight || 360;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) {
      canvas.width = Math.round(w * dpr);
      canvas.height = Math.round(h * dpr);
    }
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);

    if (sim.view === "map") {
      drawArenaMapRegion(0, 0, w, h, false);
    } else {
      draw3DChase(w, h);
    }
  }

  // ---- Event Listeners ----
  const p1KeyMap = {
    ArrowLeft: "left", ArrowRight: "right", ArrowUp: "up", ArrowDown: "down",
    KeyA: "left", KeyD: "right", KeyW: "up", KeyS: "down"
  };
  const p1WasdMap = { KeyA: "left", KeyD: "right", KeyW: "up", KeyS: "down" };
  const p2ArrowMap = { ArrowLeft: "left", ArrowRight: "right", ArrowUp: "up", ArrowDown: "down" };

  window.addEventListener("keydown", (e) => {
    if (e.target && e.target.closest && e.target.closest("input, select, textarea, button, a, [contenteditable]")) return;
    if (e.code === "Space") {
      e.preventDefault();
      if (e.repeat) return;
      if (sim.done) resetMatch(true);
      else sim.playing = !sim.playing;
      syncHud();
      return;
    }
    if (e.code === "KeyR" && !e.repeat) {
      resetMatch(true);
      return;
    }
    if (e.code === "KeyV" && !e.repeat) {
      sim.view = sim.view === "chase" ? "map" : "chase";
      viewSel.value = sim.view;
      return;
    }
    if (sim.mode === "duel-2p") {
      if (p1WasdMap[e.code]) {
        e.preventDefault();
        if (!sim.playing && !sim.done) sim.playing = true;
        heldP1.set(e.code, p1WasdMap[e.code]);
        paintPadButtons();
      } else if (p2ArrowMap[e.code]) {
        e.preventDefault();
        if (!sim.playing && !sim.done) sim.playing = true;
        heldP2.set(e.code, p2ArrowMap[e.code]);
      } else if (!e.repeat && sim.playing) {
        if (e.code === "KeyF") queuedActions[0].add("launch");
        if (e.code === "KeyG") queuedActions[0].add("shield");
        if (e.code === "Enter" || e.code === "Slash") { e.preventDefault(); queuedActions[1].add("launch"); }
        if (e.code === "ShiftRight" || e.code === "Period") queuedActions[1].add("shield");
      }
      return;
    }

    if (p1KeyMap[e.code]) {
      e.preventDefault();
      if (!sim.playing && !sim.done) sim.playing = true;
      heldP1.set(e.code, p1KeyMap[e.code]);
      paintPadButtons();
    } else if (!e.repeat && sim.playing && isDuelMode()) {
      if (e.code === "KeyF") queuedActions[0].add("launch");
      if (e.code === "KeyG") queuedActions[0].add("shield");
    }
  });

  window.addEventListener("keyup", (e) => {
    heldP1.delete(e.code);
    heldP2.delete(e.code);
    paintPadButtons();
  });
  window.addEventListener("blur", clearInputs);
  document.addEventListener("visibilitychange", () => { if (document.hidden) clearInputs(); });

  for (const b of padButtons) {
    b.addEventListener("pointerdown", (e) => {
      if (!sim.playing && !sim.done) sim.playing = true;
      b.setPointerCapture(e.pointerId);
      heldP1.set(e.pointerId, b.dataset.key);
      paintPadButtons();
    });
    b.addEventListener("lostpointercapture", (e) => {
      heldP1.delete(e.pointerId);
      paintPadButtons();
    });
  }

  tagBtn.addEventListener("click", () => {
    if (sim.playing && isDuelMode()) queuedActions[0].add("launch");
  });
  shieldBtn.addEventListener("click", () => {
    if (sim.playing && isDuelMode()) queuedActions[0].add("shield");
  });
  startBtn.addEventListener("click", () => {
    if (sim.done) resetMatch(true);
    else { sim.playing = !sim.playing; syncHud(); }
  });
  resetBtn.addEventListener("click", () => resetMatch(true));
  modeSel.addEventListener("change", () => {
    sim.mode = modeSel.value;
    resetMatch(false);
  });
  viewSel.addEventListener("change", () => {
    sim.view = viewSel.value;
    renderFrame();
  });
  callsignIn.addEventListener("change", () => {
    sim.names[0] = sanitizeCallsign(callsignIn.value, "Viper");
    callsignIn.value = sim.names[0];
    syncHud();
  });
  throttleIn.addEventListener("input", () => {
    throttleOut.textContent = `${throttleIn.value}%`;
  });
  if (invertYIn && controller) {
    invertYIn.addEventListener("change", () => controller.setInvertPitch(invertYIn.checked));
  }

  // ---- Animation Loop ----
  let lastTs = performance.now();
  function loop(now) {
    const dt = Math.min(0.05, Math.max(0.001, (now - lastTs) / 1000));
    lastTs = now;
    // Always poll gamepad so Options/Cross/Share work even while paused or finished
    const gp = pollGamepad(dt);
    if (sim.playing && !sim.done) {
      stepSim(dt, gp);
    }
    syncHud();
    renderFrame();
    requestAnimationFrame(loop);
  }

  // ---- Deterministic Verification Hook (no gameplay change) ----
  window.S3ArcadeDogfight = Object.freeze({
    getState: () => ({
      mode: sim.mode,
      view: sim.view,
      playing: sim.playing,
      done: sim.done,
      timeS: +sim.timeS.toFixed(3),
      names: sim.names.slice(),
      points: sim.points.slice(),
      rangeM: +sim.rangeM.toFixed(2),
      inReach: sim.closeEnough,
      shotsCount: sim.shots.length,
      shieldActive: [sim.timeS < sim.shieldUntil[0], sim.timeS < sim.shieldUntil[1]],
      gateScores: sim.gateScores.map((s) => s.slice()),
      throttle: Number(throttleIn.value),
      pilotBankDeg: +sim.pilots[0].bankDeg.toFixed(2),
      pilotPitchDeg: +sim.pilots[0].pitchDeg.toFixed(2),
      gamepadConnected: Boolean(lastGpState && lastGpState.connected),
      gamepadIsPlayStation: Boolean(lastGpState && lastGpState.isPlayStation),
      gamepadFamily: lastGpState ? lastGpState.family : "none",
      gamepadLabel: lastGpState ? lastGpState.label : "",
      message: sim.message,
      result: sim.result
    }),
    setMode: (m) => { modeSel.value = m; sim.mode = m; resetMatch(false); },
    setView: (v) => { viewSel.value = v; sim.view = v; renderFrame(); },
    start: () => { if (sim.done) resetMatch(true); else { sim.playing = true; syncHud(); } },
    reset: (autoStart) => resetMatch(autoStart),
    fireTag: (seat = 0) => { queuedActions[seat].add("launch"); },
    raiseShield: (seat = 0) => { queuedActions[seat].add("shield"); },
    pollGamepadNow: (dt = 0.05) => { const gp = pollGamepad(dt); syncHud(); return gp; },
    triggerRumble: (ms = 80) => { if (controller) controller.rumble(ms, 0.3, 0.2); },
    stepSim: (dt) => { const gp = pollGamepad(dt); stepSim(dt, gp); syncHud(); renderFrame(); }
  });

  resetMatch(false);
  requestAnimationFrame(loop);
})();
