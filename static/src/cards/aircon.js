// Daikin AC card with mode buttons, temperature stepper, fan rate, and swing.
// Setpoints are applied optimistically: the value the user requests is painted
// immediately and the device command lands in the background (with a three-dot
// "applying" indicator), so rapid clicks feel instant.
import { applyOptimistic } from "../api.js";
import { expandedDetails, effectiveValue, isApplying } from "../state.js";
import { applyingDots, fanIcon } from "../icons.js";
import { roundHalf, formatProgramTime } from "../utils.js";

const AC_MODES = [
  { value: "auto", label: "Auto" },
  { value: "cold", label: "Cold" },
  { value: "hot", label: "Heat" },
  { value: "dry", label: "Dry" },
  { value: "fan", label: "Fan" },
];

// Fan rate codes mirror the Daikin unit's f_rate field exactly: "A" auto,
// "B" quiet, "3".."7" = speed levels 1-5. The select sends these string codes
// back verbatim; a numeric 1-4 model here no longer matched the device.
const AC_FAN_RATES = [
  { code: "A", label: "Auto" },
  { code: "B", label: "Quiet" },
  { code: "3", label: "Low" },
  { code: "4", label: "Med-Low" },
  { code: "5", label: "Med" },
  { code: "6", label: "High" },
  { code: "7", label: "Max" },
];

function formatTemp(v) {
  if (v === undefined || v === null) return "--";
  return `${v.toFixed(1).replace(/\.0$/, "")}°C`;
}

function fanDirLabel(v) {
  if (v === 0 || v === "0") return "Swing";
  if (v === 3 || v === "3") return "Fixed";
  return String(v);
}

export function airconCard(device, deviceMap) {
  const card = document.createElement("div");
  card.className = "device-card advanced";

  // Optimistic-aware values: the pending override (if any) wins until the real
  // state reconciles, so the card shows exactly what the user last requested.
  const on = effectiveValue(device, "on");
  const mode = effectiveValue(device, "mode");
  const targetTemp = effectiveValue(device, "targetTemp");
  const fanRate = effectiveValue(device, "fanRate");
  const fanDir = effectiveValue(device, "fanDir");

  // Daikin multi-split: one shared outdoor compressor, so this unit being ON
  // in a different mode than another ON unit makes the system raise device
  // error 10000. Flash this unit's active mode button while that's the case
  // (the whole mismatched set flashes) until the modes match again.
  const inModeConflict = !!on &&
    mode !== undefined &&
    [...(deviceMap || new Map()).values()].some((other) =>
      other.cardType === "aircon" && other.id !== device.id &&
      effectiveValue(other, "on") &&
      effectiveValue(other, "mode") !== undefined &&
      effectiveValue(other, "mode") !== mode
    );

  // Header: name + applying indicator (while a change is landing) + power switch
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
    applyOptimistic(device.id, "aircon", { on: input.checked }, { pow: input.checked })
  );

  const slider = document.createElement("span");
  slider.className = "slider";

  label.appendChild(input);
  label.appendChild(slider);

  header.appendChild(name);
  if (isApplying(device.id)) header.appendChild(applyingDots());
  header.appendChild(label);
  card.appendChild(header);

  // Indoor / outdoor temps and target
  const temps = document.createElement("div");
  temps.className = "sensors";
  const hum = device.humidityPct;
  const inPart = hum !== undefined && hum !== null
    ? `In ${formatTemp(device.indoorTempC)} · ${Math.round(hum)}%`
    : `In ${formatTemp(device.indoorTempC)}`;
  const parts = [
    inPart,
    `Out ${formatTemp(device.outdoorTempC)}`,
    `Set ${formatTemp(targetTemp)}`,
  ];
  temps.textContent = parts.join("  •  ");
  card.appendChild(temps);

  // Mode buttons (applied optimistically; selecting a mode also turns the unit on)
  const modeRow = document.createElement("div");
  modeRow.className = "mode-row";
  for (const m of AC_MODES) {
    const btn = document.createElement("button");
    btn.textContent = m.label;
    btn.className = mode === m.value ? "mode-btn active" : "mode-btn";
    if (inModeConflict && mode === m.value) btn.classList.add("mode-conflict");
    btn.addEventListener("click", () =>
      applyOptimistic(device.id, "aircon", { mode: m.value, on: true }, { mode: m.value, pow: true, temp: targetTemp })
    );
    modeRow.appendChild(btn);
  }
  card.appendChild(modeRow);

  // Temperature stepper — optimistic, so rapid clicks accumulate instantly.
  const tempRow = document.createElement("div");
  tempRow.className = "temp-row";
  const tempLabel = document.createElement("span");
  tempLabel.className = "control-label";
  tempLabel.textContent = "Target";

  const minusBtn = document.createElement("button");
  minusBtn.textContent = "−";
  minusBtn.className = "temp-btn";
  const plusBtn = document.createElement("button");
  plusBtn.textContent = "+";
  plusBtn.className = "temp-btn";

  const tempDisplay = document.createElement("span");
  tempDisplay.className = "temp-display";
  tempDisplay.textContent =
    targetTemp !== undefined && targetTemp !== null ? formatTemp(targetTemp) : "--";

  const step = (delta) => {
    // Live read (pending overrides win) so rapid repeated presses
    // accumulate correctly even before the card rebuilds.
    const cur = effectiveValue(device, "targetTemp");
    const base = typeof cur === "number" ? cur : 25;
    const next = roundHalf(base + delta);
    applyOptimistic(device.id, "aircon", { targetTemp: next }, { temp: next });
  };
  minusBtn.addEventListener("click", () => step(-0.5));
  plusBtn.addEventListener("click", () => step(0.5));

  tempRow.appendChild(tempLabel);
  tempRow.appendChild(minusBtn);
  tempRow.appendChild(tempDisplay);
  tempRow.appendChild(plusBtn);
  card.appendChild(tempRow);

  // Fan rate + swing (a spinning fan icon shows while the unit is running)
  const controlsRow = document.createElement("div");
  controlsRow.className = "controls-row";

  const fanLabel = document.createElement("span");
  fanLabel.className = "control-label";
  fanLabel.appendChild(document.createTextNode("Fan rate "));
  fanLabel.appendChild(fanIcon(!!on)); // spins while the fan is running

  const fanSelect = document.createElement("select");
  fanSelect.className = "fan-select";
  for (const { code, label } of AC_FAN_RATES) {
    const opt = document.createElement("option");
    opt.value = code;
    opt.textContent = label;
    if (fanRate === code) opt.selected = true;
    fanSelect.appendChild(opt);
  }
  fanSelect.addEventListener("change", () => {
    const code = fanSelect.value; // string Daikin code, e.g. "A" / "5"
    applyOptimistic(device.id, "aircon", { fanRate: code }, { fanRate: code });
  });

  const swingLabel = document.createElement("label");
  swingLabel.className = "switch small";
  const swingInput = document.createElement("input");
  swingInput.type = "checkbox";
  const swingOn = fanDir !== "0" && fanDir !== 0;
  swingInput.checked = swingOn;
  swingInput.addEventListener("change", () => {
    const dir = swingInput.checked ? 0 : 3; // 0 = swing, 3 = fixed
    applyOptimistic(device.id, "aircon", { fanDir: dir }, { fanDir: dir });
  });
  const swingSlider = document.createElement("span");
  swingSlider.className = "slider";
  swingLabel.appendChild(swingInput);
  swingLabel.appendChild(swingSlider);

  const swingText = document.createElement("span");
  swingText.className = "control-label";
  swingText.textContent = "Swing";

  controlsRow.appendChild(fanLabel);
  controlsRow.appendChild(fanSelect);
  controlsRow.appendChild(swingText);
  controlsRow.appendChild(swingLabel);
  card.appendChild(controlsRow);

  // Expandable details: swing state, current program, today's energy
  const detailsToggle = document.createElement("button");
  detailsToggle.className = "details-toggle";
  const isOpen = expandedDetails.has(device.id);
  detailsToggle.textContent = isOpen ? "Hide details ▾" : "Details ▸";
  detailsToggle.addEventListener("click", () => {
    if (expandedDetails.has(device.id)) {
      expandedDetails.delete(device.id);
      detailsToggle.textContent = "Details ▸";
    } else {
      expandedDetails.add(device.id);
      detailsToggle.textContent = "Hide details ▾";
    }
    renderExpanded(card, device, detailsToggle);
  });
  card.appendChild(detailsToggle);
  if (isOpen) renderExpanded(card, device, detailsToggle);

  return card;
}

function renderExpanded(card, device, detailsToggle) {
  let box = card.querySelector(".expanded-details");
  if (box) box.remove();
  if (!expandedDetails.has(device.id)) return; // collapsed: nothing to show

  const rows = [];
  // Fan direction (0 = swing, 3 = fixed)
  if (device.fanDir !== undefined && device.fanDir !== null) {
    const swingOn = device.fanDir !== 0 && device.fanDir !== "0";
    rows.push(["Swing", swingOn ? "On" : "Fixed"]);
  }
  if (device.program && device.program.length > 0) {
    for (const p of device.program) {
      const time = formatProgramTime(p.startTime, p.duration);
      let label = p.name || "Program";
      if (p.active) label += " (active)";
      if (time) label += " " + time;
      rows.push(["Program", label]);
    }
  }
  if (device.humidityPct !== undefined && device.humidityPct !== null)
    rows.push(["Humidity", `${device.humidityPct} %`]);
  if (device.compressorFreq !== undefined && device.compressorFreq !== null)
    rows.push(["Compressor", `${device.compressorFreq} Hz`]);
  if (device.todayRuntimeMin !== undefined && device.todayRuntimeMin !== null)
    rows.push(["Running today", `${Math.floor(device.todayRuntimeMin / 60)}h ${device.todayRuntimeMin % 60}m`]);
  if (device.estimatedCostToday !== undefined && device.estimatedCostToday !== null)
    rows.push(["Cost today", `${device.estimatedCostToday.toFixed(2)} лв`]);
  if (Array.isArray(device.dailyEnergyKwhEstimates) && device.dailyEnergyKwhEstimates.length > 0) {
    // dailyEnergyKwhEstimates is a flat array of 7 values (Mon..Sun), last = today
    const vals = device.dailyEnergyKwhEstimates;
    const today = vals[vals.length - 1];
    const yesterday = vals.length > 1 ? vals[vals.length - 2] : null;
    const avg = vals.reduce((a, b) => a + b, 0) / vals.length;
    rows.push(["Energy today", `${today.toFixed(2)} kWh`]);
    if (yesterday !== null) rows.push(["Energy yesterday", `${yesterday.toFixed(2)} kWh`]);
    rows.push(["7-day avg", `${avg.toFixed(2)} kWh`]);
  }
  if (device.todayEnergyKwhEstimate !== undefined && device.todayEnergyKwhEstimate !== null)
    rows.push(["Energy today (est)", `${device.todayEnergyKwhEstimate.toFixed(2)} kWh`]);
  if (device.errorCode !== undefined && device.errorCode !== null && String(device.errorCode) !== "0")
    rows.push(["Error code", String(device.errorCode)]);

  box = document.createElement("div");
  box.className = "expanded-details details-panel";
  if (rows.length === 0) {
    box.textContent = "No details available";
  } else {
    for (const [k, v] of rows) {
      const row = document.createElement("div");
      row.className = "details-row";
      const key = document.createElement("span");
      key.className = "details-key";
      key.textContent = k;
      const val = document.createElement("span");
      val.className = "details-value";
      val.textContent = v;
      row.appendChild(key);
      row.appendChild(val);
      box.appendChild(row);
    }
  }
  card.insertBefore(box, detailsToggle);
}
