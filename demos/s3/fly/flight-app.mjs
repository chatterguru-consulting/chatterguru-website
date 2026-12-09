import {initialFlight, instruments, scriptedReplay, stepFlight, tickSeconds} from "./flight-model.mjs";

const field = id => document.getElementById(id);
const items = Object.fromEntries(["watch", "pilot", "play", "reset", "camera", "seek", "timeline",
  "pilotControls", "throttle", "power", "elapsed", "status", "flightViewport", "airspeed", "altitude",
  "heading", "bank", "pitch"].map(id => [id, field(id)]));
const renderer = window.surveyFlight;
const controller = window.S3FlightGamepad ? window.S3FlightGamepad.createController() : null;
let lastGp = null;
const replay = scriptedReplay();
const held = new Map();
const keys = {
  ArrowLeft: "left", Numpad4: "left", ArrowRight: "right", Numpad6: "right",
  ArrowUp: "up", Numpad8: "up", ArrowDown: "down", Numpad2: "down",
  KeyQ: "yawLeft", KeyE: "yawRight", KeyW: "faster", KeyS: "slower",
};
let mode = "watch";
let current = replay[0];
let cursor = 0;
let playing = false;
let lastFrame = 0;
let accumulated = 0;
let animation;

function render() {
  const values = instruments(current);
  items.airspeed.textContent = `${values.airspeed.toFixed(1)} m/s`;
  items.altitude.textContent = `${values.altitude.toFixed(0)} m`;
  for (const id of ["heading", "bank", "pitch"]) items[id].textContent = `${values[id].toFixed(1)}°`;
  items.elapsed.textContent = `${current.timeS.toFixed(1)} s`;
  items.seek.value = cursor;
  items.power.textContent = `${items.throttle.value}%`;
  window.surveyFlight?.applySample(current);
}

function releaseControls() {
  held.clear();
  for (const button of document.querySelectorAll("[data-held]")) delete button.dataset.held;
}
function setPlaying(value) {
  cancelAnimationFrame(animation);
  playing = value;
  lastFrame = 0;
  accumulated = 0;
  items.play.textContent = value ? "Pause" : mode === "watch" ? "Play flight"
    : current.timeS ? "Resume flight" : "Start flying";
  if (value) {
    items.flightViewport.focus({preventScroll:true});
    animation = requestAnimationFrame(frame);
  } else releaseControls();
}
function reset() {
  cursor = 0;
  current = initialFlight();
  setPlaying(false);
  items.throttle.value = "35";
  items.status.textContent = mode === "watch"
    ? "Scripted Workbench reference flight. Play or drag the timeline."
    : "Ready airborne. Hold a control to maneuver and release it to center.";
  render();
}
function choose(next) {
  mode = next;
  items.watch.setAttribute("aria-pressed", String(next === "watch"));
  items.pilot.setAttribute("aria-pressed", String(next === "pilot"));
  items.timeline.hidden = next !== "watch";
  items.pilotControls.hidden = next !== "pilot";
  reset();
}
function advance() {
  if (mode === "watch") {
    if (cursor === replay.length - 1) return false;
    current = replay[++cursor];
    return true;
  }
  if (current.timeS >= 120) return false;
  const intents = new Set(held.values());
  const axis = (positive, negative) => Number(intents.has(positive)) - Number(intents.has(negative));
  let dThr = axis("faster", "slower");
  let roll = axis("right", "left");
  let pitch = axis("up", "down");
  let rudder = axis("yawRight", "yawLeft");
  if (lastGp && lastGp.connected) {
    if (dThr === 0) dThr = (lastGp.held.dpadUp ? 1 : 0) - (lastGp.held.dpadDown ? 1 : 0);
    if (Math.abs(lastGp.bank) > Math.abs(roll)) roll = lastGp.bank;
    if (Math.abs(lastGp.pitch) > Math.abs(pitch)) pitch = lastGp.pitch;
    if (Math.abs(lastGp.rudder) > Math.abs(rudder)) rudder = lastGp.rudder;
  }
  items.throttle.value = Math.max(0, Math.min(100, items.throttle.valueAsNumber + dThr));
  const next = stepFlight(current, {
    throttle: items.throttle.valueAsNumber / 100, aileron: 0.35 * roll,
    elevator: 0.35 * pitch, rudder: 0.35 * rudder,
  });
  if (!next) return false;
  current = next;
  return true;
}
function frame(now) {
  if (!playing) return;
  if (lastFrame) accumulated += Math.min((now - lastFrame) / 1000, 0.125);
  lastFrame = now;
  if (accumulated >= tickSeconds) {
    while (accumulated >= tickSeconds) {
      if (!advance()) {
        setPlaying(false);
        items.status.textContent = mode === "watch" ? "Replay complete. Drag the timeline to review."
          : "Lesson ended at the reference plane or flight limit. Reset to fly again.";
        render();
        return;
      }
      accumulated -= tickSeconds;
    }
    render();
  }
  animation = requestAnimationFrame(frame);
}

items.watch.onclick = () => choose("watch");
items.pilot.onclick = () => choose("pilot");
items.reset.onclick = reset;
items.camera.onchange = () => window.surveyFlight?.setCamera(items.camera.value);
items.throttle.oninput = () => { items.power.textContent = `${items.throttle.value}%`; };
items.seek.oninput = () => {
  setPlaying(false);
  cursor = items.seek.valueAsNumber;
  current = replay[cursor];
  render();
};
items.play.onclick = () => {
  if (mode === "watch" && cursor === replay.length - 1) reset();
  setPlaying(!playing);
  items.status.textContent = playing ? (mode === "watch" ? "Playing the reference flight." : "You have the controls.") : "Paused.";
};
window.addEventListener("keydown", event => {
  if (event.code === "Escape" && playing) {
    setPlaying(false);
    items.status.textContent = "Paused.";
  }
  if (mode !== "pilot" || !playing || !keys[event.code] || event.altKey || event.ctrlKey || event.metaKey
      || event.target.closest?.("input, button, select")) return;
  event.preventDefault();
  held.set(event.code, keys[event.code]);
});
window.addEventListener("keyup", event => held.delete(event.code));
window.addEventListener("blur", releaseControls);
document.addEventListener("visibilitychange", () => { if (document.hidden) setPlaying(false); });
for (const button of document.querySelectorAll("[data-intent]")) {
  button.addEventListener("pointerdown", event => {
    if (!playing || mode !== "pilot" || event.button !== 0) return;
    event.preventDefault();
    button.setPointerCapture(event.pointerId);
    held.set(event.pointerId, button.dataset.intent);
    button.dataset.held = "";
  });
  const release = event => {
    held.delete(event.pointerId);
    delete button.dataset.held;
  };
  for (const type of ["pointerup", "pointercancel", "lostpointercapture"]) button.addEventListener(type, release);
}

if (renderer) {
  reset();
  items.play.disabled = items.reset.disabled = false;
  if (controller) {
    let wasConnected = false;
    const pollGp = () => {
      const gp = controller.poll();
      lastGp = gp;
      if (gp.connected && !wasConnected) {
        wasConnected = true;
        items.status.textContent = `${gp.label}. Press × to fly, △ for camera, Options to play/pause.`;
      } else if (!gp.connected && wasConnected) {
        wasConnected = false;
      }
      if (gp.connected) {
        if (gp.pressed.options) items.play.click();
        if (gp.pressed.share) items.reset.click();
        if (gp.pressed.cross) {
          if (mode !== "pilot") choose("pilot");
          if (!playing) items.play.click();
        }
        if (gp.pressed.triangle) {
          items.camera.value = items.camera.value === "chase" ? "inspect" : "chase";
          items.camera.onchange();
        }
      }
      requestAnimationFrame(pollGp);
    };
    requestAnimationFrame(pollGp);
  }
} else {
  items.status.textContent = "3D could not start. Try a browser with WebGL enabled.";
  items.pilot.disabled = items.watch.disabled = true;
}
