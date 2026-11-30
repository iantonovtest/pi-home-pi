// Air purifier device card.
import { setPurifier } from "../api.js";
import { effectiveValue, isApplying, expandedDetails } from "../state.js";
import { applyingDots, fanIcon } from "../icons.js";

const PURIFIER_MODES = [
  { value: "auto", label: "Auto" },
  { value: "silent", label: "Silent" },
  { value: "favorite", label: "Favorite" },
  { value: "fan", label: "Fan" },
];

export function airPurifierCard(device) {
  const card = document.createElement("div");
  card.className = "device-card advanced";

  const header = document.createElement("div");
  header.className = "advanced-header";

  const name = document.createElement("span");
  name.className = "device-name";
  name.textContent = device.name;

  const label = document.createElement("label");
  label.className = "switch";
  const input = document.createElement("input");
  input.type = "checkbox";
  input.checked = effectiveValue(device, "on");
  input.addEventListener("change", () => setPurifier(device.id, { pow: input.checked }));
  const slider = document.createElement("span");
  slider.className = "slider";
  label.appendChild(input);
  label.appendChild(slider);

  header.appendChild(name);
  if (isApplying(device.id)) header.appendChild(applyingDots());
  if (effectiveValue(device, "on")) header.appendChild(fanIcon(true));
  header.appendChild(label);
  card.appendChild(header);

  // Sensor readouts
  const sensors = document.createElement("div");
  sensors.className = "sensors";
  const readouts = [];
  if (device.aqi !== undefined && device.aqi !== null) readouts.push(`PM2.5 ${device.aqi}`);
  if (device.temperature !== undefined && device.temperature !== null) readouts.push(`${device.temperature}\u00b0C`);
  if (device.humidity !== undefined && device.humidity !== null) readouts.push(`${device.humidity}% RH`);
  sensors.textContent = readouts.join("  •  ");
  card.appendChild(sensors);

  if (device.filterLifeRemainingPct !== undefined && device.filterLifeRemainingPct !== null) {
    const filterNote = document.createElement("div");
    filterNote.className = device.filterLifeRemainingPct <= 5 ? "off-cycle-note" : "sensors";
    filterNote.textContent = `Filter life: ${device.filterLifeRemainingPct}%${device.filterLifeRemainingPct <= 5 ? " — replace soon" : ""}`;
    card.appendChild(filterNote);
  }

  // Display values honor optimistic overrides (pending background changes).
  const on = effectiveValue(device, "on");
  const mode = effectiveValue(device, "mode");
  const favoriteLevel = effectiveValue(device, "favoriteLevel");
  const controlsDisabled = !on;

  // Mode row
  const modeRow = document.createElement("div");
  modeRow.className = "mode-row wrap";
  if (controlsDisabled) modeRow.classList.add("disabled");
  PURIFIER_MODES.forEach(({ value, label: modeLabel }) => {
    const btn = document.createElement("button");
    btn.textContent = modeLabel;
    btn.className = mode === value ? "mode-btn active" : "mode-btn";
    btn.disabled = controlsDisabled;
    btn.addEventListener("click", () => setPurifier(device.id, { mode: value }));
    modeRow.appendChild(btn);
  });
  card.appendChild(modeRow);

  // Favorite level stepper, only meaningful in Favorite mode
  if (mode === "favorite") {
    const levelRow = document.createElement("div");
    levelRow.className = "temp-row";
    if (controlsDisabled) levelRow.classList.add("disabled");

    const minusBtn = document.createElement("button");
    minusBtn.className = "temp-btn";
    minusBtn.textContent = "-";
    minusBtn.disabled = controlsDisabled;
    minusBtn.addEventListener("click", () =>
      setPurifier(device.id, { favoriteLevel: Math.max(0, (favoriteLevel ?? 1) - 1) })
    );

    const levelDisplay = document.createElement("span");
    levelDisplay.className = "temp-display";
    levelDisplay.textContent = favoriteLevel ?? "--";

    const plusBtn = document.createElement("button");
    plusBtn.className = "temp-btn";
    plusBtn.textContent = "+";
    plusBtn.disabled = controlsDisabled;
    plusBtn.addEventListener("click", () =>
      setPurifier(device.id, { favoriteLevel: Math.min(14, (favoriteLevel ?? 1) + 1) })
    );

    levelRow.appendChild(minusBtn);
    levelRow.appendChild(levelDisplay);
    levelRow.appendChild(plusBtn);
    card.appendChild(levelRow);
  }

  // LED / buzzer / child lock toggles
  const togglesRow = document.createElement("div");
  togglesRow.className = "controls-row";

  [
    { label: "LED", key: "led", value: effectiveValue(device, "led") },
    { label: "Buzzer", key: "buzzer", value: effectiveValue(device, "buzzer") },
    { label: "Lock", key: "childLock", value: effectiveValue(device, "childLock") },
  ].forEach(({ label: toggleLabel, key, value }) => {
    const btn = document.createElement("button");
    btn.className = "speed-btn";
    btn.textContent = `${toggleLabel}: ${value ? "On" : "Off"}`;
    btn.addEventListener("click", () => setPurifier(device.id, { [key]: !value }));
    togglesRow.appendChild(btn);
  });
  card.appendChild(togglesRow);

  // Collapsible details: filter hours, motor speed, average AQI
  const detailsToggle = document.createElement("button");
  detailsToggle.className = "details-toggle";

  const details = document.createElement("div");
  details.className = "details-panel";
  const isExpanded = expandedDetails.has(device.id);
  details.classList.toggle("hidden", !isExpanded);
  detailsToggle.textContent = isExpanded ? "Details ▴" : "Details ▾";

  const rows = [
    ["Motor speed", device.motorSpeed !== undefined && device.motorSpeed !== null ? `${device.motorSpeed} rpm` : "--"],
    ["Average PM2.5", device.averageAqi ?? "--"],
    ["Filter hours used", device.filterHoursUsed ?? "--"],
    ["Favorite RPM", device.favoriteRpm ?? "--"],
  ];

  rows.forEach(([rowLabel, value]) => {
    const row = document.createElement("div");
    row.className = "details-row";

    const key = document.createElement("span");
    key.className = "details-key";
    key.textContent = rowLabel;

    const val = document.createElement("span");
    val.className = "details-value";
    val.textContent = value;

    row.appendChild(key);
    row.appendChild(val);
    details.appendChild(row);
  });

  detailsToggle.addEventListener("click", () => {
    const hidden = details.classList.toggle("hidden");
    detailsToggle.textContent = hidden ? "Details ▾" : "Details ▴";
    if (hidden) {
      expandedDetails.delete(device.id);
    } else {
      expandedDetails.add(device.id);
    }
  });

  card.appendChild(detailsToggle);
  card.appendChild(details);

  return card;
}
