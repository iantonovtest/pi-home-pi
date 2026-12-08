// "Live Power" system card: a neon gauge of the whole-home instantaneous
// power draw (Shelly EM, with a 24 h-average marker), a compressor-load
// gauge (Daikin outdoor unit, one shared compressor reported as frequency
// by the primary AC), and the appliances that are running right now. Like
// the climate overview it isn't tied to a single device, so it's rendered
// straight from the device map in render.js.

const TYPE_LABELS = {
  aircon: "AC",
  tv: "TV",
  airpurifier: "Purifier",
  vacuum: "Vacuum",
  waterheater: "Heater",
  heos: "Audio",
  ventilation: "Vent",
};

// Module scope: render.js rebuilds every card from scratch on each 5s poll,
// so each gauge's previously shown reading survives here and the arc eases
// from the old value to the new one instead of jumping.
let lastPowerPct = 0;
let lastCompPct = 0;
// Previously shown numeric readings, so the numbers can tween between polls
// (the arc transitions are CSS-driven from the pct values above).
let lastPowerW = null;
let lastCompHz = 0;
// Average whole-home power over the last 24 h (watts), fetched from the
// energy-profile endpoint and cached here so the card can paint it
// synchronously on every 5s rebuild without re-fetching each time.
let avg24WCache = null;
let avg24Inflight = false;
// Live refs into the current power gauge so a late energy-profile response
// can move the 24 h marker + label in place (guarded by isConnected).
let liveAvgRefs = null;

export function livePowerCard(deviceMap) {
  const card = document.createElement("div");
  card.className = "device-card advanced live-power-card";

  const meter = [...deviceMap.values()].find((d) => d.cardType === "powermeter");

  const header = document.createElement("div");
  header.className = "advanced-header";
  const name = document.createElement("span");
  name.className = "device-name";
  name.textContent = "Live Power";
  const badge = document.createElement("span");
  badge.className = "mode-badge";
  if (meter && meter.on) {
    badge.style.background = "#1f4a33";
    badge.textContent = "ONLINE";
  } else {
    badge.style.background = "#5a2d2d";
    badge.textContent = "OFFLINE";
  }
  header.appendChild(name);
  header.appendChild(badge);
  card.appendChild(header);

  const body = document.createElement("div");
  body.className = "live-power-body";
  card.appendChild(body);

  if (!meter || !meter.on || meter.totalPower === null || meter.totalPower === undefined) {
    const off = document.createElement("div");
    off.className = "sensors";
    off.textContent = "Power meter unreachable";
    body.appendChild(off);
    return card;
  }

  const power = meter.totalPower; // watts
  const history = Array.isArray(meter.history) ? meter.history : [];
  const peak = history.reduce((m, h) => Math.max(m, h.power || 0), 0);

  // Adaptive scale: at least 2 kW, comfortably above the recent peak,
  // rounded up to the next 2 kW so the end label stays a clean number.
  const maxW = Math.max(2000, Math.ceil((peak * 1.25) / 2000) * 2000);
  const pct = Math.max(0, Math.min(100, (power / maxW) * 100));

  const gauges = document.createElement("div");
  gauges.className = "lp-gauges";
  gauges.appendChild(buildPowerGauge(power, maxW, pct, peak, meter));
  gauges.appendChild(buildCompressorGauge(deviceMap));
  body.appendChild(gauges);
  body.appendChild(buildRunningList(deviceMap));

  return card;
}

// Shared gauge core: builds the 260° arc (track + optional peak tick +
// optional 24 h-average tick + value arc + end labels) and an empty centered
// readout the caller fills in.
function createGauge({ gradId, stops, peakPct = null, avgPct = null, endLabels = ["0", ""], glowClass = "" }) {
  const wrap = document.createElement("div");
  wrap.className = "lp-gauge";

  const NS = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(NS, "svg");
  svg.setAttribute("viewBox", "0 0 240 170");

  const cx = 120;
  const cy = 100;
  const r = 80;
  const from = -130; // degrees from 12 o'clock, clockwise
  const to = 130;

  const defs = document.createElementNS(NS, "defs");
  const grad = document.createElementNS(NS, "linearGradient");
  grad.setAttribute("id", gradId);
  grad.setAttribute("x1", "0");
  grad.setAttribute("y1", "0");
  grad.setAttribute("x2", "1");
  grad.setAttribute("y2", "0");
  for (const [offset, color] of stops) {
    const stop = document.createElementNS(NS, "stop");
    stop.setAttribute("offset", offset);
    stop.setAttribute("stop-color", color);
    grad.appendChild(stop);
  }
  defs.appendChild(grad);
  svg.appendChild(defs);

  // Track (full 260° sweep).
  const track = document.createElementNS(NS, "path");
  track.setAttribute("d", arcPath(cx, cy, r, from, to));
  track.setAttribute("fill", "none");
  track.setAttribute("stroke", "#3a3a3a");
  track.setAttribute("stroke-width", "11");
  track.setAttribute("stroke-linecap", "round");
  svg.appendChild(track);

  // Optional peak marker: a tick at the given percentage of the sweep.
  if (peakPct != null && peakPct > 0) {
    const a = from + (peakPct / 100) * (to - from);
    const [x1, y1] = pointOnArc(cx, cy, r - 9, a);
    const [x2, y2] = pointOnArc(cx, cy, r + 9, a);
    const tick = document.createElementNS(NS, "line");
    tick.setAttribute("x1", x1);
    tick.setAttribute("y1", y1);
    tick.setAttribute("x2", x2);
    tick.setAttribute("y2", y2);
    tick.setAttribute("stroke", "#e0a94a");
    tick.setAttribute("stroke-width", "2");
    tick.setAttribute("stroke-linecap", "round");
    tick.setAttribute("opacity", "0.8");
    svg.appendChild(tick);
  }

  // Optional 24 h-average marker (cyan). Positioned by the caller once data
  // arrives; starts hidden at 0.
  let avgTick = null;
  if (avgPct !== undefined) {
    const a = from + ((avgPct ?? 0) / 100) * (to - from);
    const [x1, y1] = pointOnArc(cx, cy, r - 9, a);
    const [x2, y2] = pointOnArc(cx, cy, r + 9, a);
    avgTick = document.createElementNS(NS, "line");
    avgTick.setAttribute("x1", x1);
    avgTick.setAttribute("y1", y1);
    avgTick.setAttribute("x2", x2);
    avgTick.setAttribute("y2", y2);
    avgTick.setAttribute("stroke", "#67e8f9");
    avgTick.setAttribute("stroke-width", "2");
    avgTick.setAttribute("stroke-linecap", "round");
    avgTick.setAttribute("opacity", avgPct != null ? "0.9" : "0");
    avgTick.setAttribute("class", "lp-avg-tick");
    svg.appendChild(avgTick);
  }

  // Value arc: same geometry, but pathLength=100 so stroke-dasharray is a
  // plain percentage, and a CSS transition eases it to the new value.
  const value = document.createElementNS(NS, "path");
  value.setAttribute("d", arcPath(cx, cy, r, from, to));
  value.setAttribute("fill", "none");
  value.setAttribute("stroke", `url(#${gradId})`);
  value.setAttribute("stroke-width", "11");
  value.setAttribute("stroke-linecap", "round");
  value.setAttribute("pathLength", "100");
  value.setAttribute("class", `lp-arc${glowClass ? " " + glowClass : ""}`);
  svg.appendChild(value);

  for (const [endDeg, text] of [[from, endLabels[0]], [to, endLabels[1]]]) {
    const [lx, ly] = pointOnArc(cx, cy, r - 20, endDeg);
    const label = document.createElementNS(NS, "text");
    label.setAttribute("x", lx);
    label.setAttribute("y", ly + 4);
    label.setAttribute("text-anchor", "middle");
    label.setAttribute("class", "lp-scale-label");
    label.textContent = text;
    svg.appendChild(label);
  }

  wrap.appendChild(svg);

  const readout = document.createElement("div");
  readout.className = "lp-readout";
  wrap.appendChild(readout);

  return { wrap, svg, value, readout, avgTick };
}

// Smooth arc animation. The CSS-transition approach used to drive this
// doesn't work here: render.js rebuilds the card in memory before attaching
// it, so the "set from-value, force reflow, set to-value" trick runs on a
// detached node and the browser never sees a baseline — the arc snapped.
// rAF tweening instead: set the from-dash synchronously, then interpolate
// every frame; the frames continue once the card lands in the DOM. Uses the
// same duration/easing as the number readout so arc and digits move in lock
// step. Stops cleanly if the node is torn down mid-tween (rebuild).
function animateArc(value, svg, fromPct, toPct) {
  const clamp = (v) => Math.max(0.1, Math.min(100, v));
  value.setAttribute("stroke-dasharray", `${clamp(fromPct)} 100`);
  if (Math.abs(toPct - fromPct) < 1e-9) return;
  const start = performance.now();
  const step = (now) => {
    if (!value.isConnected) return;
    const t = Math.min(1, (now - start) / TWEEN_MS);
    const p = fromPct + (toPct - fromPct) * easeOutCubic(t);
    value.setAttribute("stroke-dasharray", `${clamp(p)} 100`);
    if (t < 1) requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
}

// Smooth number readout: eases the displayed value from `from` to `to` with
// requestAnimationFrame so the digits glide instead of snapping on each
// 5s rebuild. Stops cleanly if the node is torn down mid-tween (rebuild).
const TWEEN_MS = 1100;
const easeOutCubic = (t) => 1 - Math.pow(1 - t, 3);

function tweenText(valueEl, from, to, fmt) {
  // Paint the from-value synchronously: the readout node is created with the
  // target text, and without this the first frame would flash the new value
  // before the tween pulls it back.
  valueEl.textContent = fmt(from);
  if (Math.abs(to - from) < 1e-9) {
    return;
  }
  const start = performance.now();
  const step = (now) => {
    if (!valueEl.isConnected) return;
    const t = Math.min(1, (now - start) / TWEEN_MS);
    valueEl.textContent = fmt(from + (to - from) * easeOutCubic(t));
    if (t < 1) requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
}

function setReadout(readout, text, unit, color) {
  const valueEl = document.createElement("span");
  valueEl.className = "lp-value";
  valueEl.textContent = text;
  readout.appendChild(valueEl);
  if (unit) {
    const unitEl = document.createElement("span");
    unitEl.className = "lp-unit";
    unitEl.textContent = unit;
    readout.appendChild(unitEl);
  }
  readout.style.color = color;
  return valueEl;
}

function buildPowerGauge(powerW, maxW, pct, peakW, meter) {
  const avg24W = avg24WCache;
  const { wrap, svg, value, readout, avgTick } = createGauge({
    gradId: "lpGrad",
    stops: [["0%", "#22d3ee"], ["45%", "#4ade80"], ["75%", "#facc15"], ["100%", "#f87171"]],
    peakPct: (Math.min(peakW, maxW) / maxW) * 100,
    avgPct: avg24W != null ? Math.min(avg24W / maxW, 1) * 100 : null,
    endLabels: ["0", `${(maxW / 1000).toFixed(0)} kW`],
  });

  // Readout: tween the digits from the previously shown value (first mount
  // glides up from zero); the unit is fixed for the target so it never
  // flickers W→kW mid-animation.
  const unit = powerW >= 1000 ? "kW" : "W";
  const valueEl = setReadout(
    readout,
    unit === "kW" ? (powerW / 1000).toFixed(2) : String(Math.round(powerW)),
    unit,
    pct < 35 ? "#4ade80" : pct < 70 ? "#fbbf24" : "#f87171"
  );
  tweenText(valueEl, lastPowerW != null ? lastPowerW : 0, powerW, (v) =>
    unit === "kW" ? (v / 1000).toFixed(2) : String(Math.round(v))
  );
  lastPowerW = powerW;

  animateArc(value, svg, lastPowerPct, pct);
  lastPowerPct = pct;

  // Meta row: voltage + 24 h average power (marker color matches the tick).
  const meta = document.createElement("div");
  meta.className = "lp-meta";
  const vol = (meter.channels || [])[0] && (meter.channels || [])[0].voltage;
  const volEl = document.createElement("span");
  volEl.textContent = vol != null ? `${Math.round(vol)} V` : "";
  meta.appendChild(volEl);

  const avgEl = document.createElement("span");
  avgEl.className = "lp-trend lp-24avg";
  avgEl.textContent = avg24W != null ? `24 h avg ${Math.round(avg24W)} W` : "24 h avg …";
  meta.appendChild(avgEl);
  wrap.appendChild(meta);

  // Late-resolving fetch updates marker + label in place (or next rebuild).
  liveAvgRefs = { svg, avgTick, avgEl, maxW };
  fetchAvg24(meter.id);

  return wrap;
}

// Average whole-home power over the last 24 h. The energy-profile endpoint
// gives hourly kWh for today (partial) and yesterday (full day), so the
// rolling 24 h window is today's hours + yesterday's matching tail.
function fetchAvg24(meterId) {
  if (avg24Inflight) return;
  avg24Inflight = true;
  fetch(`/api/devices/${meterId}/energy-profile`)
    .then((r) => (r.ok ? r.json() : null))
    .then((data) => {
      if (!data) return;
      const today = Array.isArray(data.today) ? data.today : [];
      const yesterday = Array.isArray(data.yesterday) ? data.yesterday : [];
      const sum = (a) => a.reduce((s, v) => s + (Number.isFinite(v) ? v : 0), 0);
      const tail = yesterday.slice(-Math.max(0, 24 - today.length));
      const totalKwh = sum(today) + sum(tail);
      if (today.length + tail.length > 0) {
        avg24WCache = (totalKwh / 24) * 1000;
        updateAvgInDom();
      }
    })
    .catch(() => {})
    .finally(() => {
      avg24Inflight = false;
    });
}

// If the energy-profile response arrives between 5s rebuilds, move the
// marker and refresh the label in place instead of waiting for the next one.
function updateAvgInDom() {
  const refs = liveAvgRefs;
  if (!refs || avg24WCache == null) return;
  if (!refs.svg.isConnected) return;
  refs.avgEl.textContent = `24 h avg ${Math.round(avg24WCache)} W`;
  if (refs.avgTick) {
    const pct = Math.min(avg24WCache / refs.maxW, 1) * 100;
    const a = -130 + (pct / 100) * 260;
    const [x1, y1] = pointOnArc(120, 100, 80 - 9, a);
    const [x2, y2] = pointOnArc(120, 100, 80 + 9, a);
    refs.avgTick.setAttribute("x1", x1);
    refs.avgTick.setAttribute("y1", y1);
    refs.avgTick.setAttribute("x2", x2);
    refs.avgTick.setAttribute("y2", y2);
    refs.avgTick.setAttribute("opacity", "0.9");
  }
}

// Compressor-load gauge. The Daikin multi-split has one outdoor compressor;
// every indoor unit reports the same frequency (Hz), so we take the max of
// whatever's currently reported (guards against per-unit poll jitter).
const COMPRESSOR_MAX_HZ = 80; // history max has been 72 Hz

function buildCompressorGauge(deviceMap) {
  const units = [...deviceMap.values()].filter(
    (d) => d.cardType === "aircon" && typeof d.compressorFreq === "number"
  );
  const freq = units.length ? Math.max(...units.map((d) => d.compressorFreq)) : 0;
  const source = units.sort((a, b) => b.compressorFreq - a.compressorFreq)[0] || null;
  const idle = !source || freq <= 0;
  const pct = Math.max(0, Math.min(100, (freq / COMPRESSOR_MAX_HZ) * 100));

  const { wrap, svg, value, readout } = createGauge({
    gradId: "lpCompGrad",
    stops: [["0%", "#38bdf8"], ["55%", "#818cf8"], ["100%", "#c084fc"]],
    endLabels: ["0", `${COMPRESSOR_MAX_HZ} Hz`],
    glowClass: "lp-glow-blue",
  });

  if (idle) {
    setReadout(readout, "idle", "", "#666");
    lastCompHz = 0;
  } else {
    const valueEl = setReadout(readout, String(Math.round(freq)), "Hz", pct < 40 ? "#60a5fa" : pct < 75 ? "#a78bfa" : "#c084fc");
    tweenText(valueEl, lastCompHz, freq, (v) => String(Math.round(v)));
    lastCompHz = freq;
  }

  animateArc(value, svg, lastCompPct, pct);
  lastCompPct = pct;

  // Meta row: which unit reports it + that it's the shared outdoor unit.
  const meta = document.createElement("div");
  meta.className = "lp-meta";
  const srcEl = document.createElement("span");
  srcEl.textContent = source ? source.name : "no data";
  meta.appendChild(srcEl);
  const tagEl = document.createElement("span");
  tagEl.className = "lp-trend";
  tagEl.textContent = "outdoor unit";
  meta.appendChild(tagEl);
  wrap.appendChild(meta);

  return wrap;
}

function buildRunningList(deviceMap) {
  const wrap = document.createElement("div");
  wrap.className = "lp-running";

  const running = [...deviceMap.values()].filter(
    (d) => d.on && d.cardType !== "powermeter"
  );

  const title = document.createElement("div");
  title.className = "lp-running-title";
  title.textContent = running.length ? `Running now · ${running.length}` : "Nothing running";
  wrap.appendChild(title);

  if (running.length === 0) {
    const none = document.createElement("div");
    none.className = "sensors";
    none.textContent = "All devices are off";
    wrap.appendChild(none);
    return wrap;
  }

  const ul = document.createElement("ul");
  ul.className = "lp-running-list";
  for (const d of running) {
    const li = document.createElement("li");
    li.className = "lp-running-item";
    const dot = document.createElement("span");
    dot.className = "lp-dot";
    const label = document.createElement("span");
    label.textContent = d.name;
    const tag = document.createElement("span");
    tag.className = "lp-tag";
    tag.textContent = TYPE_LABELS[d.cardType] || d.cardType;
    li.appendChild(dot);
    li.appendChild(label);
    li.appendChild(tag);
    ul.appendChild(li);
  }
  wrap.appendChild(ul);

  return wrap;
}

// Point on the gauge arc. angleDeg is measured from 12 o'clock, clockwise.
function pointOnArc(cx, cy, r, angleDeg) {
  const a = (angleDeg * Math.PI) / 180;
  return [cx + r * Math.sin(a), cy - r * Math.cos(a)];
}

function arcPath(cx, cy, r, fromDeg, toDeg) {
  const [x1, y1] = pointOnArc(cx, cy, r, fromDeg);
  const [x2, y2] = pointOnArc(cx, cy, r, toDeg);
  const largeArc = toDeg - fromDeg > 180 ? 1 : 0;
  return `M ${x1.toFixed(2)} ${y1.toFixed(2)} A ${r} ${r} 0 ${largeArc} 1 ${x2.toFixed(2)} ${y2.toFixed(2)}`;
}
