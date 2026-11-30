// Global UI state shared across cards.
//
// expandedDetails: device ids whose detail section is currently open. The
// "details" expand button is a plain card-level affordance (independent of the
// on/off power toggle), and its open state has to survive the 5s re-render.
export const expandedDetails = new Set();

// Per-device interaction flags, used to skip mid-keystroke re-renders.
export const uiState = { userIsInteracting: false };

// ---- Optimistic control updates ------------------------------------------
// The UI used to block on every mutation (await the device round-trip, then
// repaint), which made setpoint steppers feel unresponsive: a 10 °C change in
// 0.5 °C steps took ~20 sequential round-trips before the display moved.
//
// Now a mutation is applied optimistically: the requested value is merged into
// `pendingChanges` and painted immediately, the device command fires in the
// background, and the override is dropped as soon as the real device state
// catches up (reconciled on each poll and on each POST response). This lets the
// user rapid-click while the device settles.
//
// pendingChanges: deviceId -> partial device-state object keyed by the DEVICE
// field names the card reads (e.g. targetTemp, mode, fanRate, on, setpoint).
export const pendingChanges = new Map();

// pendingTs: deviceId -> epoch ms of the most recent optimistic write for that
// device. Used to expire overrides that never reconcile (dead device, failed
// request) so the UI eventually reflects reality instead of a stale guess.
export const pendingTs = new Map();

// applyingCount: deviceId -> number of in-flight background mutation requests.
// A card shows a small three-dot "applying" indicator while this is > 0.
export const applyingCount = new Map();

export function isApplying(deviceId) {
  return (applyingCount.get(deviceId) || 0) > 0;
}

// Read the effective (optimistic-aware) value for a device field: the pending
// override wins until it is reconciled away, otherwise the last real value.
export function effectiveValue(device, field) {
  const p = pendingChanges.get(device.id);
  if (p && p[field] !== undefined) return p[field];
  return device[field];
}
