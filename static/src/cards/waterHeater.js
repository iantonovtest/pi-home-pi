// Water heater card: 24h temp/setpoint/heating chart, temp setpoint, auto/manual,
// and slow PWM as an on/off toggle + duty-cycle seconds (on/off per cycle).
// Setpoints are applied optimistically (paint now, land in the background with a
// three-dot indicator); a pulsing heat icon shows while the heater is firing.
import { applyOptimistic } from "../api.js";
import { effectiveValue, isApplying } from "../state.js";
import { applyingDots, heatIcon } from "../icons.js";
import { formatDuration } from "../utils.js";

const CHART_W = 600;
const CHART_H = 160;
const DAY_MS = 24 * 3600 * 1000;

// Local-midnight (seconds) of the day containing `sec` — DST-safe.
function localMidnight(sec) {
  const d = new Date(sec * 1000);
  d.setHours(0, 0, 0, 0);
  return Math.floor(d.getTime() / 1000);
}

function drawChart(canvas, history, onRuns, schedule, useSchedule) {
  const ctx = canvas.getContext("2d");
  const dpr = window.devicePixelRatio || 1;
  canvas.width = CHART_W * dpr;
  canvas.height = CHART_H * dpr;
  ctx.scale(dpr, dpr);
  ctx.clearRect(0, 0, CHART_W, CHART_H);
  ctx.font = "10px sans-serif";

  const padL = 32, padR = 10, padT = 12, padB = 26;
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

  // Heating-on background bands. With change-only storage the on-state only
  // exists on transition timestamps, so it is rendered from explicit
  // [start, end, inferred?] run intervals; fall back to per-point ticks for
  // old data. inferred=1 (controller flag missed the run; heat-up detected
  // from the temp rise) renders hatched.
  if (Array.isArray(onRuns) && onRuns.length) {
    for (const [s, e, inf] of onRuns) {
      const x0 = Math.max(padL, x(s));
      const x1 = Math.min(CHART_W - padR, x(e));
      if (!(x1 > x0)) continue;
      if (inf) {
        ctx.fillStyle = "rgba(255, 112, 67, 0.10)";
        ctx.fillRect(x0, padT, x1 - x0, plotH);
        ctx.save();
        ctx.beginPath();
        ctx.rect(x0, padT, x1 - x0, plotH);
        ctx.clip();
        ctx.strokeStyle = "rgba(255, 112, 67, 0.45)";
        ctx.lineWidth = 1;
        ctx.beginPath();
        for (let hx = x0 - plotH; hx < x1; hx += 6) {
          ctx.moveTo(hx, padT + plotH);
          ctx.lineTo(hx + plotH, padT);
        }
        ctx.stroke();
        ctx.restore();
      } else {
        ctx.fillStyle = "rgba(255, 112, 67, 0.16)";
        ctx.fillRect(x0, padT, x1 - x0, plotH);
      }
    }
  } else {
    for (const p of pts) {
      if (p.on) ctx.fillRect(Math.max(padL, x(p.t)), padT, 2.2, plotH);
    }
  }

  // Effective setpoint line (dashed amber) — manual mode only. The
  // history's effSetpoint is a step series (a point is recorded only when
  // the setpoint changes), so draw it as a staircase: hold each value
  // horizontally until the next change, then step. The last value is
  // extended to the right edge so the current target is visible across the
  // whole chart. In AUTO (schedule) mode the yellow dotted step line below
  // shows the governing setpoint instead.
  let started = false;
  if (!useSchedule) {
    const spPts = pts
      .filter((p) => p.sp !== null && p.sp !== undefined)
      .map((p) => [p.t, p.sp])
      .sort((a, b) => a[0] - b[0]);
    if (spPts.length) {
      const clampY = (v) => Math.min(Math.max(y(v), padT), padT + plotH);
      const t1s = t0 / 1000 + DAY_MS / 1000;
      ctx.strokeStyle = "#e0a94a";
      ctx.setLineDash([4, 3]);
      ctx.lineWidth = 1.4;
      ctx.beginPath();
      ctx.moveTo(x(spPts[0][0]), clampY(spPts[0][1]));
      for (let i = 1; i < spPts.length; i++) {
        const [t, sp] = spPts[i];
        ctx.lineTo(x(t), clampY(spPts[i - 1][1])); // hold previous value up to change
        ctx.lineTo(x(t), clampY(sp)); // step to the new value
      }
      ctx.lineTo(x(t1s), clampY(spPts[spPts.length - 1][1])); // extend current value to right edge
      ctx.stroke();
      ctx.setLineDash([]);
    }
  }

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

  // Schedule: the enabled slots as a yellow dotted step line across the
  // plot — AUTO mode only (the schedule governs then). A slot set at H:M
  // holds until the next enabled slot, wrapping at midnight; before the
  // first slot of a day the previous day's last slot governs.
  const slots = (schedule || []).filter((s) => s.enabled)
    .map((s) => ({ m: s.hour * 60 + s.minute, sp: s.setpoint }))
    .sort((a, b) => a.m - b.m);
  if (slots.length > 0 && useSchedule) {
    const t0s = t0 / 1000, t1s = t0s + 86400;
    const day0 = localMidnight(t0s);
    const segs = [[0, slots[0].m, slots[slots.length - 1].sp]]; // pre-midnight: last slot of prev day
    for (let i = 0; i < slots.length; i++) {
      const e = i + 1 < slots.length ? slots[i + 1].m : 1440;
      segs.push([slots[i].m, e, slots[i].sp]);
    }
    let baseSp = null;
    for (let i = slots.length - 1; i >= 0; i--) {
      if (day0 + slots[i].m * 60 < t0s) { baseSp = slots[i].sp; break; }
    }
    if (baseSp === null) baseSp = slots[slots.length - 1].sp; // t0 before today's first slot
    const events = [];
    for (let k = 0; k <= 2; k++) {
      const m0 = localMidnight(day0 + k * 86400); // re-derive: DST-safe
      for (const [a, b, sp] of segs) {
        const t = m0 + a * 60;
        if (t > t0s && t < t1s) events.push([t, sp]);
      }
    }
    events.sort((u, v) => u[0] - v[0]);
    ctx.save();
    ctx.beginPath();
    ctx.rect(padL, padT, plotW, plotH);
    ctx.clip();
    ctx.strokeStyle = "rgba(255, 214, 64, 0.85)";
    ctx.lineWidth = 1.4;
    ctx.setLineDash([5, 4]);
    ctx.beginPath();
    let cur = baseSp;
    const cy = (v) => Math.max(padT, Math.min(padT + plotH, y(v)));
    ctx.moveTo(x(t0s), cy(cur));
    for (const [t, sp] of events) {
      ctx.lineTo(x(t), cy(cur));
      cur = sp;
      ctx.lineTo(x(t), cy(cur));
    }
    ctx.lineTo(x(t1s), cy(cur));
    ctx.stroke();
    ctx.restore();
  }
}

// Module-level history cache so the 5 s poll's card rebuild can paint the
// chart synchronously (no blank-canvas flash), while the data itself is
// re-fetched at most once per HISTORY_TTL_MS. Schedule comes from the
// (fresh, 5 s-polled) device status, not the 1-min history fetch.
const HISTORY_TTL_MS = 60 * 1000;
const historyCache = new Map(); // deviceId -> { fetchedAt, points, onRuns }

function refreshHistory(deviceId, canvas, schedule, useSchedule) {
  const cached = historyCache.get(deviceId);
  // Paint whatever we have right now, synchronously.
  drawChart(canvas, cached ? cached.points : [], cached ? cached.onRuns : [], schedule, useSchedule);
  if (cached && Date.now() - cached.fetchedAt < HISTORY_TTL_MS) return;
  fetch(`/api/devices/${deviceId}/waterheater/history`, { cache: "no-store" })
    .then((r) => r.json())
    .then((data) => {
      const points = data.history || [];
      const onRuns = data.onRuns || [];
      historyCache.set(deviceId, { fetchedAt: Date.now(), points, onRuns });
      if (canvas.isConnected) drawChart(canvas, points, onRuns, schedule, useSchedule);
    })
    .catch(() => {});
}

export function waterHeaterCard(device) {
  const card = document.createElement("div");
  card.className = "device-card advanced waterheater-wide";

  // Optimistic-aware values
  const enabled = effectiveValue(device, "enabled");
  const setpoint = effectiveValue(device, "setpoint");
  // Auto/Manual really means "schedule on/off" on the controller: schedule
  // enabled → the slot setpoints govern (AUTO); disabled → the manual
  // setpoint governs directly (MANUAL).
  const scheduleOn = effectiveValue(device, "useSchedule");
  const mode = scheduleOn ? "auto" : "manual";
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
  // AUTO: the schedule's active slot governs — show the effective setpoint
  // as the headline target. Showing the manual value here reads as "the
  // heater is set to 55" while it actually targets 45. The manual value
  // goes secondary (only when it differs).
  if (scheduleOn && typeof device.effSetpoint === "number") {
    parts.push(`Set ${device.effSetpoint.toFixed(1)}°C (sched)`);
    if (typeof setpoint === "number" && setpoint !== device.effSetpoint) {
      parts.push(`manual ${setpoint.toFixed(1)}°C`);
    }
  } else {
    parts.push(`Set ${setpoint !== undefined ? setpoint.toFixed(1) : "--"}°C`);
  }
  if (device.heaterOn) {
    parts.push("Heating");
    if (device.heatingSinceSec !== undefined) parts.push(`(${formatDuration(device.heatingSinceSec)})`);
  }
  sensors.textContent = parts.join("  •  ");
  card.appendChild(sensors);

  // Schedule slots from the controller (cached 10 min server-side); the
  // active slot is highlighted.
  const slots = (device.schedule || []).filter((s) => s.enabled);
  if (slots.length) {
    const row = document.createElement("div");
    row.className = "sched-row";
    const lbl = document.createElement("span");
    lbl.className = "sched-lbl";
    lbl.textContent = "Schedule";
    row.appendChild(lbl);
    const activeIdx = device.useSchedule ? device.activeSlot : null;
    const byTime = [...slots].sort((a, b) => (a.hour * 60 + a.minute) - (b.hour * 60 + b.minute));
    for (const s of byTime) {
      const chip = document.createElement("span");
      chip.className = "sched-chip" + (s.i === activeIdx ? " active" : "");
      chip.textContent =
        `${String(s.hour).padStart(2, "0")}:${String(s.minute).padStart(2, "0")} → ${Math.round(s.setpoint)}°`;
      row.appendChild(chip);
    }
    card.appendChild(row);
  }

  // 24 h temperature / setpoint / heating chart
  const chart = document.createElement("canvas");
  chart.className = "wh-chart";
  card.appendChild(chart);
  const legend = document.createElement("div");
  legend.className = "wh-legend";
  // Legend: the setpoint line (manual) / schedule line (auto) swap with
  // mode, so only the governing one is listed.
  legend.innerHTML =
    '<span class="lg lg-temp"></span>temp' +
    (scheduleOn
      ? '<span class="lg lg-sched"></span>schedule'
      : '<span class="lg lg-sp"></span>setpoint') +
    '<span class="lg lg-on"></span>heating<span class="lg lg-oninf"></span>heating (inferred)';
  card.appendChild(legend);

  // Mode: auto / manual
  const modeRow = document.createElement("div");
  modeRow.className = "mode-row";
  const autoBtn = document.createElement("button");
  autoBtn.textContent = "Auto";
  autoBtn.className = mode === "auto" ? "mode-btn active" : "mode-btn";
  autoBtn.addEventListener("click", () =>
    applyOptimistic(device.id, "waterheater", { useSchedule: true }, { useSchedule: true })
  );
  const manualBtn = document.createElement("button");
  manualBtn.textContent = "Manual";
  manualBtn.className = mode === "manual" ? "mode-btn active" : "mode-btn";
  manualBtn.addEventListener("click", () =>
    applyOptimistic(device.id, "waterheater", { useSchedule: false }, { useSchedule: false })
  );
  modeRow.appendChild(autoBtn);
  modeRow.appendChild(manualBtn);
  card.appendChild(modeRow);

  // Setpoint stepper — optimistic, rapid clicks accumulate instantly.
  const tempRow = document.createElement("div");
  tempRow.className = "temp-row";
  const tempLabel = document.createElement("span");
  tempLabel.className = "control-label";
  tempLabel.appendChild(document.createTextNode(scheduleOn ? "Manual temp " : "Temp "));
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
  refreshHistory(device.id, chart, device.schedule || [], scheduleOn);

  return card;
}
