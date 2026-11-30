// Water heater card: 24h temp/setpoint/heating chart, temp setpoint, auto/manual,
// and slow PWM as an on/off toggle + duty-cycle seconds (on/off per cycle).
// Setpoints are applied optimistically (paint now, land in the background with a
// three-dot indicator); a pulsing heat icon shows while the heater is firing.
import { applyOptimistic } from "../api.js";
import { effectiveValue, isApplying } from "../state.js";
import { applyingDots, heatIcon } from "../icons.js";
import { formatDuration } from "../utils.js";

const CHART_W = 600;
const CHART_H = 130;
const DAY_MS = 24 * 3600 * 1000;

function drawChart(canvas, history) {
  const ctx = canvas.getContext("2d");
  const dpr = window.devicePixelRatio || 1;
  canvas.width = CHART_W * dpr;
  canvas.height = CHART_H * dpr;
  ctx.scale(dpr, dpr);
  ctx.clearRect(0, 0, CHART_W, CHART_H);
  ctx.font = "10px sans-serif";

  const padL = 32, padR = 10, padT = 12, padB = 18;
  const plotW = CHART_W - padL - padR;
  const plotH = CHART_H - padT - padB;

  const nowMs = Math.floor(Date.now() / 1000) * 1000;
  const t0 = nowMs - DAY_MS;

  const pts = history.filter((p) => p.t * 1000 >= t0);
  const vals = [];
  for (const p of pts) {
    if (p.temp !== null && p.temp !== undefined) vals.push(p.temp);
    if (p.sp !== null && p.sp !== undefined) vals.push(p.sp);
  }
  if (vals.length === 0) {
    ctx.fillStyle = "#777";
    ctx.textAlign = "center";
    ctx.fillText("No data for the last 24 h", CHART_W / 2, CHART_H / 2);
    return;
  }
  let lo = Math.min(...vals), hi = Math.max(...vals);
  const span = hi - lo;
  lo -= span > 0 ? span * 0.12 : 1;
  hi += span > 0 ? span * 0.12 : 1;

  const x = (t) => padL + ((t * 1000 - t0) / DAY_MS) * plotW;
  const y = (v) => padT + (1 - (v - lo) / (hi - lo)) * plotH;

  // Grid + Y labels (4 lines).
  ctx.strokeStyle = "#3a3a3a";
  ctx.fillStyle = "#999";
  ctx.textAlign = "right";
  ctx.lineWidth = 1;
  for (let i = 0; i <= 3; i++) {
    const v = lo + ((hi - lo) * i) / 3;
    const yy = y(v);
    ctx.beginPath();
    ctx.moveTo(padL, yy);
    ctx.lineTo(CHART_W - padR, yy);
    ctx.stroke();
    ctx.fillText(v.toFixed(0) + "°", padL - 4, yy + 3);
  }

  // X labels every 6 hours.
  ctx.textAlign = "center";
  for (let h = 0; h <= 24; h += 6) {
    const t = t0 / 1000 + h * 3600;
    const d = new Date(t * 1000);
    ctx.fillText(`${d.getHours().toString().padStart(2, "0")}:00`, x(t), CHART_H - 5);
  }

  // Heating-on background bands.
  ctx.fillStyle = "rgba(255, 112, 67, 0.16)";
  for (const p of pts) {
    if (p.on) ctx.fillRect(Math.max(padL, x(p.t)), padT, 2.2, plotH);
  }

  // Setpoint line (dashed amber).
  ctx.strokeStyle = "#e0a94a";
  ctx.setLineDash([4, 3]);
  ctx.lineWidth = 1.4;
  ctx.beginPath();
  let started = false;
  for (const p of pts) {
    if (p.sp === null || p.sp === undefined) { started = false; continue; }
    if (!started) { ctx.moveTo(x(p.t), y(p.sp)); started = true; }
    else ctx.lineTo(x(p.t), y(p.sp));
  }
  ctx.stroke();
  ctx.setLineDash([]);

  // Temp line (green).
  ctx.strokeStyle = "#4caf50";
  ctx.lineWidth = 1.6;
  ctx.beginPath();
  started = false;
  for (const p of pts) {
    if (p.temp === null || p.temp === undefined) { started = false; continue; }
    if (!started) { ctx.moveTo(x(p.t), y(p.temp)); started = true; }
    else ctx.lineTo(x(p.t), y(p.temp));
  }
  ctx.stroke();
}

// Module-level history cache so the 5 s poll's card rebuild can paint the
// chart synchronously (no blank-canvas flash), while the data itself is
// re-fetched at most once per HISTORY_TTL_MS.
const HISTORY_TTL_MS = 60 * 1000;
const historyCache = new Map(); // deviceId -> { fetchedAt, points }

function refreshHistory(deviceId, canvas) {
  const cached = historyCache.get(deviceId);
  // Paint whatever we have right now, synchronously.
  drawChart(canvas, cached ? cached.points : []);
  if (cached && Date.now() - cached.fetchedAt < HISTORY_TTL_MS) return;
  fetch(`/api/devices/${deviceId}/waterheater/history`, { cache: "no-store" })
    .then((r) => r.json())
    .then((data) => {
      const points = data.history || [];
      historyCache.set(deviceId, { fetchedAt: Date.now(), points });
      if (canvas.isConnected) drawChart(canvas, points);
    })
    .catch(() => {});
}

export function waterHeaterCard(device) {
  const card = document.createElement("div");
  card.className = "device-card advanced waterheater-wide";

  // Optimistic-aware values
  const enabled = effectiveValue(device, "enabled");
  const setpoint = effectiveValue(device, "setpoint");
  const mode = effectiveValue(device, "mode");
  const pwmEnabled = effectiveValue(device, "pwmEnabled");

  const header = document.createElement("div");
  header.className = "advanced-header";

  const name = document.createElement("span");
  name.className = "device-name";
  name.textContent = device.name;

  const modeBadge = document.createElement("span");
  modeBadge.className = `mode-badge ${mode === "manual" ? "manual" : "auto"}`;
  modeBadge.textContent = mode === "manual" ? "MANUAL" : "AUTO";

  const label = document.createElement("label");
  label.className = "switch";
  const input = document.createElement("input");
  input.type = "checkbox";
  input.checked = !!enabled;
  input.addEventListener("change", () =>
    applyOptimistic(device.id, "waterheater", { enabled: input.checked }, { enabled: input.checked })
  );
  const slider = document.createElement("span");
  slider.className = "slider";
  label.appendChild(input);
  label.appendChild(slider);

  header.appendChild(name);
  if (isApplying(device.id)) header.appendChild(applyingDots());
  header.appendChild(modeBadge);
  header.appendChild(label);
  card.appendChild(header);

  // Current temp / setpoint / heater state
  const sensors = document.createElement("div");
  sensors.className = "sensors";
  const curTemp = device.tempC;
  const parts = [];
  parts.push(`Now ${typeof curTemp === "number" ? curTemp.toFixed(1) : "--"}°C`);
  parts.push(`Set ${setpoint !== undefined ? setpoint.toFixed(1) : "--"}°C`);
  if (device.heaterOn) {
    parts.push("Heating");
    if (device.heatingSinceSec !== undefined) parts.push(`(${formatDuration(device.heatingSinceSec)})`);
  }
  sensors.textContent = parts.join("  •  ");
  card.appendChild(sensors);

  // 24 h temperature / setpoint / heating chart
  const chart = document.createElement("canvas");
  chart.className = "wh-chart";
  card.appendChild(chart);
  const legend = document.createElement("div");
  legend.className = "wh-legend";
  legend.innerHTML =
    '<span class="lg lg-temp"></span>temp<span class="lg lg-sp"></span>setpoint<span class="lg lg-on"></span>heating';
  card.appendChild(legend);

  // Mode: auto / manual
  const modeRow = document.createElement("div");
  modeRow.className = "mode-row";
  const autoBtn = document.createElement("button");
  autoBtn.textContent = "Auto";
  autoBtn.className = mode === "auto" ? "mode-btn active" : "mode-btn";
  autoBtn.addEventListener("click", () =>
    applyOptimistic(device.id, "waterheater", { mode: "auto" }, { mode: "auto" })
  );
  const manualBtn = document.createElement("button");
  manualBtn.textContent = "Manual";
  manualBtn.className = mode === "manual" ? "mode-btn active" : "mode-btn";
  manualBtn.addEventListener("click", () =>
    applyOptimistic(device.id, "waterheater", { mode: "manual" }, { mode: "manual" })
  );
  modeRow.appendChild(autoBtn);
  modeRow.appendChild(manualBtn);
  card.appendChild(modeRow);

  // Setpoint stepper — optimistic, rapid clicks accumulate instantly.
  const tempRow = document.createElement("div");
  tempRow.className = "temp-row";
  const tempLabel = document.createElement("span");
  tempLabel.className = "control-label";
  tempLabel.appendChild(document.createTextNode("Temp "));
  tempLabel.appendChild(heatIcon(!!device.heaterOn)); // pulses while firing

  const minusBtn = document.createElement("button");
  minusBtn.textContent = "−";
  minusBtn.className = "temp-btn";
  const plusBtn = document.createElement("button");
  plusBtn.textContent = "+";
  plusBtn.className = "temp-btn";

  const tempDisplay = document.createElement("span");
  tempDisplay.className = "temp-display";
  tempDisplay.textContent = setpoint !== undefined ? `${setpoint.toFixed(1)}°C` : "--";

  const step = (delta) => {
    // Read the live value at click time (pending overrides win) so rapid
    // repeated presses accumulate correctly even when the card DOM hasn't
    // rebuilt since the previous press.
    const cur = effectiveValue(device, "setpoint");
    const base = typeof cur === "number" ? cur : 50;
    const next = Math.max(30, Math.min(70, Math.round(base + delta)));
    applyOptimistic(device.id, "waterheater", { setpoint: next }, { setpoint: next });
  };
  minusBtn.addEventListener("click", () => step(-1));
  plusBtn.addEventListener("click", () => step(1));

  tempRow.appendChild(tempLabel);
  tempRow.appendChild(minusBtn);
  tempRow.appendChild(tempDisplay);
  tempRow.appendChild(plusBtn);
  card.appendChild(tempRow);

  // PWM: master enable toggle only. The duty cycle (pwmOnSec/pwmOffSec) is
  // managed on the controller, not exposed in the UI.
  const pwmSection = document.createElement("div");
  pwmSection.className = "pwm-section";

  const pwmHeader = document.createElement("div");
  pwmHeader.className = "advanced-header";
  const pwmTitle = document.createElement("span");
  pwmTitle.className = "control-label";
  pwmTitle.textContent = "PWM";
  const pwmSwitch = document.createElement("label");
  pwmSwitch.className = "switch small";
  const pwmInput = document.createElement("input");
  pwmInput.type = "checkbox";
  pwmInput.checked = !!pwmEnabled;
  pwmInput.addEventListener("change", () =>
    applyOptimistic(device.id, "waterheater", { pwmEnabled: pwmInput.checked }, { pwm: pwmInput.checked })
  );
  const pwmSlider = document.createElement("span");
  pwmSlider.className = "slider";
  pwmSwitch.appendChild(pwmInput);
  pwmSwitch.appendChild(pwmSlider);
  pwmHeader.appendChild(pwmTitle);
  pwmHeader.appendChild(pwmSwitch);
  pwmSection.appendChild(pwmHeader);
  card.appendChild(pwmSection);

  if (enabled && mode === "manual") {
    const note = document.createElement("div");
    note.className = "off-cycle-note";
    note.textContent = "Manual mode: heater follows setpoint directly";
    card.appendChild(note);
  }

  // Paint the chart from the cache (synchronous, no flash) and refresh the
  // underlying data in the background at most once per minute.
  refreshHistory(device.id, chart);

  return card;
}
