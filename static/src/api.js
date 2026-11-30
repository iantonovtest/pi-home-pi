// All backend fetch calls. Setpoint-heavy cards apply optimistically (paint the
// requested value now, land the device command in the background, then drop the
// override once the real state catches up); the rest re-render after the call.
import { render } from "./render.js";
import { pendingChanges, pendingTs, applyingCount } from "./state.js";

export async function fetchDevices() {
  const res = await fetch("/api/devices");
  return res.json();
}

// ---- Optimistic mutation core --------------------------------------------
// beginApply/endApply track in-flight background requests so a card can show a
// three-dot "applying" indicator exactly while a change is still landing.
function beginApply(id) {
  applyingCount.set(id, (applyingCount.get(id) || 0) + 1);
}

function endApply(id) {
  const n = (applyingCount.get(id) || 0) - 1;
  if (n <= 0) applyingCount.delete(id);
  else applyingCount.set(id, n);
}

// True when the device-reported value v matches the optimistic override p for a
// field (numeric fields compared with a tiny tolerance, everything else ===).
function fieldMatches(v, p) {
  if (v === p) return true;
  if (typeof v === "number" && typeof p === "number") return Math.abs(v - p) < 1e-6;
  return false;
}

// Reconcile one device's pending override against a fresh state object: drop any
// field the device now reports as matching; drop the whole override if nothing
// is left.
export function reconcileDevice(deviceId, state) {
  const p = pendingChanges.get(deviceId);
  if (!p) return false;
  let cleared = false;
  for (const key of Object.keys(p)) {
    if (state && state[key] !== undefined && fieldMatches(state[key], p[key])) {
      delete p[key];
      cleared = true;
    }
  }
  if (!Object.keys(p).length) pendingChanges.delete(deviceId);
  return cleared;
}

// Fire a device mutation in the background while painting the requested value
// immediately.
//
//   id             device id
//   path           endpoint after /api/devices/<id>/   (e.g. "aircon")
//   displayChanges partial device-state to show right now (DEVICE field names,
//                  e.g. { targetTemp: 26 })
//   postChanges    the JSON body to POST (API field names, e.g. { temp: 26 })
//
// The override is dropped automatically once the real state catches up (via the
// POST response and/or the next poll reconciliation in render.js). On a failed
// request the override is kept (so the user can retry) but the spinner stops.
export function applyOptimistic(id, path, displayChanges, postChanges) {
  const prev = pendingChanges.get(id) || {};
  pendingChanges.set(id, { ...prev, ...displayChanges });
  pendingTs.set(id, Date.now());
  beginApply(id);
  render(); // immediate optimistic repaint

  fetch(`/api/devices/${id}/${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(postChanges),
  })
    .then((res) => {
      if (!res.ok) throw new Error("HTTP " + res.status);
      return res.json();
    })
    .then((state) => reconcileDevice(id, state)) // settle as soon as it lands
    .catch((err) => console.warn("apply failed", id, path, err))
    .finally(() => {
      endApply(id);
      render();
    });
}

// ---- Device mutations ------------------------------------------------------
// All of these go through applyOptimistic: paint the requested value
// immediately, land the device command in the background, and show a three-dot
// indicator in the device's card header while the request is in flight.
export function toggleDevice(id, on) {
  applyOptimistic(id, "toggle", { on }, {});
}

export function setMode(id, mode, extra = {}) {
  applyOptimistic(id, "mode", { mode }, { mode, ...extra });
}

export function setSpeed(id, speedHigh) {
  applyOptimistic(id, "mode", { speedHigh }, { mode: "manual", speedHigh });
}

// Purifier body field "pow" maps to device state field "on"; everything else
// keeps its name.
export function setPurifier(id, changes) {
  const display = {};
  for (const [k, v] of Object.entries(changes)) display[k === "pow" ? "on" : k] = v;
  applyOptimistic(id, "purifier", display, changes);
}

// Vacuum: only fanSpeed/childLock map to a display field (fanSpeedPreset,
// childLock); actions like start/pause change state asynchronously, so there is
// no optimistic display for those — the three dots still track the request.
export function setVacuum(id, changes) {
  const display = {};
  if (changes.fanSpeed !== undefined) display.fanSpeedPreset = changes.fanSpeed;
  if (changes.childLock !== undefined) display.childLock = changes.childLock;
  applyOptimistic(id, "vacuum", display, changes);
}

// Kept for compatibility; the aircon card now calls applyOptimistic directly.
export function setAircon(id, changes) {
  applyOptimistic(id, "aircon", { ...changes }, changes);
}

// Remote commands (D-pad, volume) have no display field to pre-paint, so they
// are fire-and-forget: the click never blocks, the next poll picks up state.
export function sendTvCommand(id, command) {
  fetch(`/api/devices/${id}/command`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ command }),
  }).catch((err) => console.warn("tv command failed", id, command, err));
}

export function togglePower(id, on) {
  applyOptimistic(id, on ? "on" : "off", { on }, {});
}

export function changeChannel(id, uri) {
  applyOptimistic(id, "channel", { sourceUri: uri }, { uri });
}

export async function startEpgScan(id) {
  const res = await fetch(`/api/devices/${id}/epg/start`, { method: "POST" });
  return res.json();
}

export async function fetchEpgState(id) {
  const res = await fetch(`/api/devices/${id}/epg`);
  return res.json();
}

export async function cancelEpgScan(id) {
  const res = await fetch(`/api/devices/${id}/epg/cancel`, { method: "POST" });
  return res.json();
}

// Kept for compatibility; the water heater card now calls applyOptimistic
// directly (its body/display field names differ per control).
export function setWaterHeater(id, changes) {
  const display = {};
  for (const [k, v] of Object.entries(changes)) display[k === "pwm" ? "pwmEnabled" : k] = v;
  applyOptimistic(id, "waterheater", display, changes);
}

// HEOS: "level" maps to the display field "volume". This CEOL firmware has
// no mute or favourite-list support, so volume is the only direct control.
export function setHeos(id, changes) {
  const display = {};
  if (changes.level !== undefined) display.volume = changes.level;
  applyOptimistic(id, "heos", display, changes);
}

// Remote command with an optimistic display override - e.g. AVR
// "Volume:32" -> { avVolume: 32 }, "Mute" -> { mute: true },
// "Input:BD" -> { input: "BD" }. Lands via the generic command endpoint.
export function applyCommandOptimistic(id, displayChanges, command) {
  applyOptimistic(id, "command", displayChanges, { command });
}
