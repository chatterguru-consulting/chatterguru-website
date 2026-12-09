/* S³ Flight Studio — Shared Browser Gamepad Controller Module
 *
 * Implements standard HTML5 Gamepad API polling with PlayStation-family detection
 * (provisional — verified via simulated Gamepad API in Chrome; physical USB/Bluetooth
 * hardware acceptance remains pending per-device testing):
 * - 12% deadzone with smooth linear ramp after deadzone (matching flight_gamepad.py)
 * - Distinguishes explicit DS4 USB/BT product IDs (054c:05c4/09cc/0ba0), broader
 *   PlayStation-family strings, and generic standard gamepads
 * - Edge-triggered face/menu buttons (no hold-repeat until released)
 * - Optional Pitch Y-axis inversion toggle
 * - Non-fatal optional dual-rumble haptic feedback (catches both sync errors and rejected promises)
 */
(function () {
  "use strict";

  const DS4_ID_RE = /(?:054c.*(?:05c4|09cc|0ba0)|dualshock\s*4)/i;
  const PS_FAMILY_RE = /\b054c\b|dualshock|dualsense|playstation|\bsony\b|\bps4\b|\bps5\b|^wireless controller\b/i;
  const DEFAULT_DEADZONE = 0.12;

  function classifyController(id) {
    const text = String(id || "");
    if (DS4_ID_RE.test(text)) {
      return {
        isPlayStation: true,
        family: "playstation_ds4_id",
        label: "Controller connected (PlayStation DS4 ID)",
      };
    }
    if (PS_FAMILY_RE.test(text)) {
      return {
        isPlayStation: true,
        family: "playstation_family",
        label: "Controller connected (PlayStation-family)",
      };
    }
    return {
      isPlayStation: false,
      family: "standard_gamepad",
      label: "Gamepad connected",
    };
  }

  function applyDeadzone(val, dz) {
    const v = Number(val) || 0;
    const mag = Math.abs(v);
    if (mag <= dz) return 0;
    const scaled = Math.min(1, (mag - dz) / (1 - dz));
    return v < 0 ? -scaled : scaled;
  }

  function applyTriggerDeadzone(val, dz) {
    const v = Math.max(0, Math.min(1, Number(val) || 0));
    if (v <= dz) return 0;
    return Math.min(1, (v - dz) / (1 - dz));
  }

  function btnPressed(gp, idx) {
    const b = gp && gp.buttons && gp.buttons[idx];
    if (!b) return false;
    return typeof b === "object" ? Boolean(b.pressed || b.value > 0.5) : Boolean(b);
  }

  function btnValue(gp, idx) {
    const b = gp && gp.buttons && gp.buttons[idx];
    if (!b) return 0;
    return typeof b === "object" ? Number(b.value || (b.pressed ? 1 : 0)) : (b ? 1 : 0);
  }

  function pickGamepad() {
    if (!navigator.getGamepads) return null;
    let pads;
    try {
      pads = navigator.getGamepads();
    } catch {
      return null;
    }
    if (!pads) return null;
    let fallback = null;
    for (let i = 0; i < pads.length; i++) {
      const gp = pads[i];
      if (!gp || !gp.connected) continue;
      if (DS4_ID_RE.test(gp.id || "") || PS_FAMILY_RE.test(gp.id || "")) return gp;
      if (!fallback) fallback = gp;
    }
    return fallback;
  }

  function readTriggers(gp, dz) {
    // Standard mapping (Chrome/Edge/Safari on Windows & macOS for PS4 USB/Bluetooth):
    // buttons[6] = L2, buttons[7] = R2 (analog 0..1)
    let l2 = btnValue(gp, 6);
    let r2 = btnValue(gp, 7);
    // Non-standard DualShock 4 HID fallback (e.g., some Linux/Firefox raw HID mappings):
    // L2/R2 may appear on axes[3]/axes[4] or axes[4]/axes[5] ranging -1 (released) to +1 (pressed)
    if (gp.mapping !== "standard" && l2 === 0 && r2 === 0 && gp.axes && gp.axes.length >= 5) {
      const aL = gp.axes[3];
      const aR = gp.axes[4];
      if (typeof aL === "number" && aL > -0.98) l2 = (aL + 1) * 0.5;
      if (typeof aR === "number" && aR > -0.98) r2 = (aR + 1) * 0.5;
    }
    return {
      l2: applyTriggerDeadzone(l2, dz),
      r2: applyTriggerDeadzone(r2, dz),
    };
  }

  function createController(opts) {
    const cfg = opts || {};
    const deadZone = typeof cfg.deadZone === "number" ? cfg.deadZone : DEFAULT_DEADZONE;
    let invertPitch = Boolean(cfg.invertPitch);
    const prev = {
      cross: false,
      circle: false,
      square: false,
      triangle: false,
      l1: false,
      r1: false,
      share: false,
      options: false,
    };
    let lastConnected = false;
    let lastId = "";

    function resetEdges() {
      for (const k of Object.keys(prev)) prev[k] = false;
    }

    function poll() {
      const gp = pickGamepad();
      if (!gp) {
        if (lastConnected) {
          lastConnected = false;
          lastId = "";
          resetEdges();
        }
        return {
          connected: false,
          isPlayStation: false,
          family: "none",
          id: "",
          label: "Gamepad: press any button",
          mapping: "",
          bank: 0,
          pitch: 0,
          rudder: 0,
          l2: 0,
          r2: 0,
          lookX: 0,
          lookY: 0,
          throttleStep: 0,
          held: { dpadUp: false, dpadDown: false, dpadLeft: false, dpadRight: false, l1: false, r1: false },
          pressed: { cross: false, circle: false, square: false, triangle: false, l1: false, r1: false, share: false, options: false },
        };
      }

      const info = classifyController(gp.id);
      lastConnected = true;
      lastId = gp.id || "Gamepad";

      const rawX = gp.axes && gp.axes.length > 0 ? gp.axes[0] : 0;
      const rawY = gp.axes && gp.axes.length > 1 ? gp.axes[1] : 0;
      const rawRX = gp.axes && gp.axes.length > 2 ? gp.axes[2] : 0;
      const rawRY = gp.axes && gp.axes.length > 3 ? gp.axes[3] : 0;

      const dpadUp = btnPressed(gp, 12);
      const dpadDown = btnPressed(gp, 13);
      const dpadLeft = btnPressed(gp, 14);
      const dpadRight = btnPressed(gp, 15);
      const l1Held = btnPressed(gp, 4);
      const r1Held = btnPressed(gp, 5);

      let bank = applyDeadzone(rawX, deadZone);
      if (bank === 0 && (dpadLeft || dpadRight)) {
        bank = (dpadRight ? 1 : 0) - (dpadLeft ? 1 : 0);
      }

      // Raw stick Y is -1 pushed forward/up, +1 pulled back/down.
      // invertPitch=false (default): push up -> nose up (+1), matching Up Arrow.
      // invertPitch=true (aircraft yoke): pull back (+1) -> nose up (+1).
      const stickPitch = applyDeadzone(rawY, deadZone);
      const pitch = invertPitch ? stickPitch : -stickPitch;

      const { l2, r2 } = readTriggers(gp, deadZone);
      const rudder = r2 - l2;
      const lookX = applyDeadzone(rawRX, deadZone);
      const lookY = applyDeadzone(rawRY, deadZone);
      const throttleStep = ((dpadUp || r1Held) ? 1 : 0) - ((dpadDown || l1Held) ? 1 : 0);

      // Standard PlayStation face/menu indices (DualShock 4 / DualSense / Xbox):
      // 0: Cross/A, 1: Circle/B, 2: Square/X, 3: Triangle/Y, 4: L1, 5: R1, 8: Share, 9: Options
      const nowBtns = {
        cross: btnPressed(gp, 0),
        circle: btnPressed(gp, 1),
        square: btnPressed(gp, 2),
        triangle: btnPressed(gp, 3),
        l1: l1Held,
        r1: r1Held,
        share: btnPressed(gp, 8),
        options: btnPressed(gp, 9),
      };
      const pressed = {};
      for (const k of Object.keys(nowBtns)) {
        pressed[k] = Boolean(nowBtns[k] && !prev[k]);
        prev[k] = nowBtns[k];
      }

      return {
        connected: true,
        isPlayStation: info.isPlayStation,
        family: info.family,
        id: lastId,
        label: info.label,
        mapping: gp.mapping || "non-standard",
        bank,
        pitch,
        rudder,
        l2,
        r2,
        lookX,
        lookY,
        throttleStep,
        held: { dpadUp, dpadDown, dpadLeft, dpadRight, l1: l1Held, r1: r1Held },
        pressed,
      };
    }

    function rumble(durationMs, weak, strong) {
      const gp = pickGamepad();
      if (!gp || !gp.vibrationActuator || typeof gp.vibrationActuator.playEffect !== "function") return;
      try {
        const result = gp.vibrationActuator.playEffect("dual-rumble", {
          startDelay: 0,
          duration: Math.max(20, Math.min(500, durationMs || 120)),
          weakMagnitude: Math.max(0, Math.min(1, weak ?? 0.35)),
          strongMagnitude: Math.max(0, Math.min(1, strong ?? 0.25)),
        });
        if (result && typeof result.catch === "function") {
          result.catch(() => {});
        }
      } catch {
        // Non-fatal: optional haptics unavailable or blocked
      }
    }

    return {
      poll,
      rumble,
      resetEdges,
      getInvertPitch: () => invertPitch,
      setInvertPitch: (v) => { invertPitch = Boolean(v); },
    };
  }

  window.S3FlightGamepad = Object.freeze({ createController, classifyController, DS4_ID_RE, PS_FAMILY_RE, DEFAULT_DEADZONE });
})();
