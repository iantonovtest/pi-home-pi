// Simple on/off card and the generic "advanced" (auto/manual + speed) card —
// the latter is used by Ventilation. Toggles are applied optimistically and the
// ventilation fan shows a spinning icon while it is actually running.
import { applyOptimistic } from "../api.js";
import { effectiveValue, isApplying } from "../state.js";
import { applyingDots, fanIcon } from "../icons.js";

export function simpleCard(device) {
  const card = document.createElement("div");
  card.className = "device-card";

  const on = effectiveValue(device, "on");

  const header = document.createElement("div");
  header.className = "advanced-header";

  const name = document.createElement("span");
  name.className = "device-name";
  name.textContent = device.name;

  const label = document.createElement("label");
  label.className = "switch";

  const input = document.createElement("input");
  input.type = "checkbox";
  input.checked = !!on;
  input.addEventListener("change", () =>
    applyOptimistic(device.id, "toggle", { on: input.checked }, {})
  );

  const slider = document.createElement("span");
  slider.className = "slider";

  label.appendChild(input);
  label.appendChild(slider);

  header.appendChild(name);
  if (isApplying(device.id)) header.appendChild(applyingDots());
  header.appendChild(label);
  card.appendChild(header);
  return card;
}

export function advancedCard(device) {
  const card = document.createElement("div");
  card.className = "device-card advanced";

  const on = effectiveValue(device, "on");
  const mode = effectiveValue(device, "mode");
  const speedHigh = effectiveValue(device, "speedHigh");

  const header = document.createElement("div");
  header.className = "advanced-header";

  const name = document.createElement("span");
  name.className = "device-name";
  name.appendChild(document.createTextNode(device.name + " "));
  name.appendChild(fanIcon(!!on)); // spins while the fan is running

  const badge = document.createElement("span");
  badge.className = `mode-badge ${mode === "manual" ? "manual" : "auto"}`;
  badge.textContent = mode === "manual" ? "MANUAL" : "AUTO";

  header.appendChild(name);
  if (isApplying(device.id)) header.appendChild(applyingDots());
  header.appendChild(badge);
  card.appendChild(header);

  // Sensor readouts
  const sensors = document.createElement("div");
  sensors.className = "sensors";
  const readouts = [];
  if (device.temperatureC !== undefined && device.temperatureC !== null) {
    readouts.push(`${device.temperatureC.toFixed ? device.temperatureC.toFixed(1) : device.temperatureC}°C`);
  }
  if (device.humidityPct !== undefined && device.humidityPct !== null) {
    readouts.push(`${device.humidityPct.toFixed ? device.humidityPct.toFixed(1) : device.humidityPct}% RH`);
  }
  sensors.textContent = readouts.join("  •  ");
  card.appendChild(sensors);

  if (device.inOffCycle) {
    const offCycle = document.createElement("div");
    offCycle.className = "off-cycle-note";
    offCycle.textContent = `In off-cycle (${device.offCycleRemainingMin ?? "?"} min remaining)`;
    card.appendChild(offCycle);
  }

  // Auto / Manual segmented control (optimistic)
  const modeRow = document.createElement("div");
  modeRow.className = "mode-row";

  const autoBtn = document.createElement("button");
  autoBtn.textContent = "Auto";
  autoBtn.className = mode === "auto" ? "mode-btn active" : "mode-btn";
  autoBtn.addEventListener("click", () =>
    applyOptimistic(device.id, "mode", { mode: "auto" }, { mode: "auto" })
  );

  const manualBtn = document.createElement("button");
  manualBtn.textContent = "Manual";
  manualBtn.className = mode === "manual" ? "mode-btn active" : "mode-btn";
  manualBtn.addEventListener("click", () =>
    applyOptimistic(device.id, "mode", { mode: "manual" }, { mode: "manual", fanOn: on })
  );

  modeRow.appendChild(autoBtn);
  modeRow.appendChild(manualBtn);
  card.appendChild(modeRow);

  // Fan on/off + speed, only meaningful/editable in manual mode (optimistic)
  const controlsRow = document.createElement("div");
  controlsRow.className = "controls-row";
  if (mode !== "manual") {
    controlsRow.classList.add("disabled");
  }

  const fanLabel = document.createElement("label");
  fanLabel.className = "switch small";
  const fanInput = document.createElement("input");
  fanInput.type = "checkbox";
  fanInput.checked = !!on;
  fanInput.disabled = mode !== "manual";
  fanInput.addEventListener("change", () =>
    applyOptimistic(device.id, "mode", { mode: "manual", on: fanInput.checked }, { mode: "manual", fanOn: fanInput.checked, speedHigh })
  );
  const fanSlider = document.createElement("span");
  fanSlider.className = "slider";
  fanLabel.appendChild(fanInput);
  fanLabel.appendChild(fanSlider);

  const fanText = document.createElement("span");
  fanText.className = "control-label";
  fanText.textContent = "Fan";

  const speedBtn = document.createElement("button");
  speedBtn.className = "speed-btn";
  speedBtn.textContent = speedHigh ? "High" : "Low";
  speedBtn.disabled = mode !== "manual";
  speedBtn.addEventListener("click", () => {
    const next = !speedHigh;
    applyOptimistic(device.id, "mode", { speedHigh: next }, { mode: "manual", speedHigh: next });
  });

  controlsRow.appendChild(fanText);
  controlsRow.appendChild(fanLabel);
  controlsRow.appendChild(speedBtn);
  card.appendChild(controlsRow);

  return card;
}
