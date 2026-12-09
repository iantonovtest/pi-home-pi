// Renders the device list into #devices. Split out from main.js so that
// api.js (and other modules) can trigger a re-render after mutations
// without creating a bootstrap-time circular dependency on main.js.
import { fetchDevices, reconcileDevice } from "./api.js";
import { deviceCard } from "./cards/index.js";
import { climateCard } from "./cards/climate.js";
import { weatherCard } from "./cards/weather.js";
import { livePowerCard } from "./cards/livePower.js";
import { waterHeaterAdvancedCard } from "./cards/waterHeaterAdvanced.js";
import { uiState, pendingChanges, pendingTs } from "./state.js";

// Renders are serialized: render() is async (it fetches before painting), and
// without a guard two overlapping renders can finish out of order — a stale
// optimistic paint can land AFTER a fresh one and repaint the old value
// ("the value jumps back"). If a render is already in flight, newer requests
// only queue a follow-up run, so exactly one render is in flight at a time
// and the last one to paint always used the newest data.
let renderInFlight = false;
let renderQueued = false;

export async function render() {
  // Don't tear down the DOM (and e.g. close an open <select>) while the
  // user is actively interacting with a control.
  if (uiState.userIsInteracting) return;
  if (renderInFlight) {
    renderQueued = true;
    return;
  }
  renderInFlight = true;
  try {
    const container = document.getElementById("devices");
    const devices = await fetchDevices();

    // Reconcile optimistic overrides against the fresh device state: drop any
    // field the device now reports as matching (its change has landed). Also
    // expire overrides that have been pending too long (device down, request
    // died) so the UI eventually reflects reality instead of a stale guess.
    for (const d of devices) reconcileDevice(d.id, d);
    for (const [id, ts] of pendingTs) {
      if (Date.now() - ts > 20000) {
        pendingChanges.delete(id);
        pendingTs.delete(id);
      }
    }

    container.innerHTML = "";

    if (devices.length === 0) {
      const empty = document.createElement("p");
      empty.className = "empty";
      empty.textContent = "No devices configured yet. Add some to config.json.";
      container.appendChild(empty);
      return;
    }

    // Water heater card goes first.
    const ordered = devices.slice().sort((a, b) => {
      const rank = (d) => (d.cardType === "waterheater" ? 0 : 1);
      return rank(a) - rank(b);
    });
    const deviceMap = new Map(devices.map((d) => [d.id, d]));
    ordered.forEach((d) => {
      container.appendChild(deviceCard(d, deviceMap));
      // The advanced water-heater card (learned weekly schedule) sits
      // right under the regular one.
      if (d.cardType === "waterheater") {
        container.appendChild(waterHeaterAdvancedCard(d));
      }
    });

    // Live Power (whole-home gauge) isn't tied to a single device either, so
    // it's appended directly here, same as the climate overview.
    container.appendChild(livePowerCard(deviceMap));
    container.appendChild(climateCard());
    container.appendChild(weatherCard());
  } finally {
    renderInFlight = false;
    if (renderQueued) {
      renderQueued = false;
      render();
    }
  }
}
