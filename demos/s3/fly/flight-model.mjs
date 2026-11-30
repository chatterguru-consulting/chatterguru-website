// Browser implementation of the fictional S³ fixed-wing reference contract.
// Coordinates are north/east/down, body axes forward/right/down, SI units.
export const tickSeconds = 1 / 32;
const gravity = 9.80665;
const mass = 1200;
const inertia = [1300, 1700, 2350];
const neutral = {throttle: 0.35, aileron: 0, elevator: 0, rudder: 0};
const norm = vector => Math.hypot(...vector);
const scale = (vector, x) => vector.map(value => value * x);
const add = (a, b) => a.map((value, i) => value + b[i]);
const cross = ([x, y, z], [a, b, c]) => [y * c - z * b, z * a - x * c, x * b - y * a];
const advance = (value, rate, interval) => add(value, scale(rate, interval));

function product([r, i, j, k], [w, x, y, z]) {
  return [r*w-i*x-j*y-k*z, r*x+i*w+j*z-k*y, r*y-i*z+j*w+k*x, r*z+i*y-j*x+k*w];
}
function rotate([w, x, y, z], vector) {
  const axis = [x, y, z];
  const twiceCross = scale(cross(axis, vector), 2);
  return add(add(vector, scale(twiceCross, w)), cross(axis, twiceCross));
}
function spin(q, rate, interval) {
  const speed = norm(rate);
  if (speed === 0) return q;
  const angle = speed * interval / 2;
  const result = product(q, [Math.cos(angle), ...scale(rate, Math.sin(angle) / speed)]);
  return scale(result, 1 / norm(result));
}

function accelerations(state, command) {
  const q = state.bodyToNedWxyz;
  const air = rotate([q[0], -q[1], -q[2], -q[3]], state.velocity);
  const [forward, right, down] = air;
  const speed = norm(air);
  const planeSpeed = Math.hypot(forward, down);
  const alpha = Math.atan2(down, forward);
  const beta = Math.atan2(right, planeSpeed);
  const temperature = 288.14 - 0.00649 * Math.max(0, -state.positionNedM[2]);
  const density = 101.29 * (temperature / 288.08) ** 5.256 / (0.2869 * temperature);
  const pressure = 0.5 * density * speed ** 2;
  const area = 16.2;
  const stall = Math.abs(alpha) >= 0.279253;
  const cl = stall ? 1.1 * Math.sin(2 * alpha) : 0.25 + 5.5 * alpha;
  const liftLimit = 3.8 * mass * gravity;
  const lift = Math.max(-liftLimit, Math.min(liftLimit, pressure * area * cl));
  const drag = pressure * area * (0.025 + cl ** 2 / (Math.PI * 0.8 * 7.47) + (stall ? 0.15 : 0));
  let force = [command.throttle * 3500, -0.35 * pressure * area * beta, 0];
  if (speed > 0) force = add(force, scale(air, -drag / speed));
  if (planeSpeed > 0) force = add(force, scale([down, 0, -forward], lift / planeSpeed));
  const [p, pitchRate, r] = state.rate;
  const moment = scale([
    1600 * command.aileron - 1500 * p,
    1300 * command.elevator - 2100 * pitchRate - 1050 * (alpha - 0.06),
    750 * command.rudder - 1300 * r + 600 * beta,
  ], pressure / 1500);
  const gyro = cross(state.rate, state.rate.map((value, i) => value * inertia[i]));
  return {
    linear: add(scale(rotate(q, force), 1 / mass), [0, 0, gravity]),
    angular: moment.map((value, i) => (value - gyro[i]) / inertia[i]),
  };
}

export function initialFlight() {
  return {timeS: 0, positionNedM: [0, 0, -600], velocity: [58, 0, 0],
    bodyToNedWxyz: [Math.cos(0.03), 0, Math.sin(0.03), 0], rate: [0, 0, 0]};
}

export function stepFlight(state, command) {
  const dt = tickSeconds;
  const q = state.bodyToNedWxyz;
  const first = accelerations(state, command);
  const middle = {
    positionNedM: advance(state.positionNedM, state.velocity, dt / 2),
    velocity: advance(state.velocity, first.linear, dt / 2),
    bodyToNedWxyz: spin(q, state.rate, dt / 2),
    rate: advance(state.rate, first.angular, dt / 2),
  };
  const slope = accelerations(middle, command);
  const next = {
    timeS: state.timeS + dt,
    positionNedM: advance(state.positionNedM, middle.velocity, dt),
    velocity: advance(state.velocity, slope.linear, dt),
    bodyToNedWxyz: spin(q, middle.rate, dt),
    rate: advance(state.rate, slope.angular, dt),
  };
  if (next.positionNedM[2] >= 0 || next.positionNedM[2] < -11000 ||
      !Object.values(next).flat().every(Number.isFinite)) return null;
  return next;
}

export function scriptedReplay() {
  const poses = [initialFlight()];
  // The 7.5 second Workbench reference input sequence.
  for (const [ticks, inputs] of [[32, {}], [96, {aileron:.35, elevator:.04, rudder:.05}], [72, {aileron:-.45}], [40, {}]]) {
    for (let i = 0; i < ticks; i++) poses.push(stepFlight(poses.at(-1), {...neutral, ...inputs}));
  }
  return poses;
}

export function instruments(state) {
  const [w, x, y, z] = state.bodyToNedWxyz;
  const degrees = angle => angle * 180 / Math.PI;
  return {
    airspeed: norm(state.velocity), altitude: -state.positionNedM[2],
    bank: degrees(Math.atan2(2 * (w*x + y*z), 1 - 2 * (x*x + y*y))),
    pitch: degrees(Math.asin(Math.max(-1, Math.min(1, 2 * (w*y - z*x))))),
    heading: (360 + degrees(Math.atan2(2 * (w*z + x*y), 1 - 2 * (y*y + z*z)))) % 360,
  };
}
