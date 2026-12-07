// "Live Power" system card: a neon gauge of the whole-home instantaneous
// power draw (Shelly EM), a compressor-load gauge (Daikin outdoor unit, one
// shared compressor reported as frequency by the primary AC), and the
// appliances that are running right now. Like the climate overview it isn't
// tied to a single device, so it's rendered straight from the device map in
// render.js.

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

// Shared gauge core: builds the 260° arc (track + optional peak tick + value
// arc + end labels) and an empty centered readout the caller fills in.
function createGauge({ gradId, stops, peakPct = null, endLabels = ["0", ""], glowClass = "" }) {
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

  return { wrap, svg, value, readout };
}

// Mount the arc at fromPct, then move it to toPct — the CSS transition on
// stroke-dasharray does the easing.
function animateArc(value, svg, fromPct, toPct) {
  value.setAttribute("stroke-dasharray", `${Math.max(fromPct, 0.1)} 100`);
  // Force the browser to register the initial dasharray before changing it.
  svg.getBoundingClientRect();
  value.setAttribute("stroke-dasharray", `${Math.max(toPct, 0.1)} 100`);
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
}

function buildPowerGauge(powerW, maxW, pct, peakW, meter) {
  const { wrap, svg, value, readout } = createGauge({
    gradId: "lpGrad",
    stops: [["0%", "#22d3ee"], ["45%", "#4ade80"], ["75%", "#facc15"], ["100%", "#f87171"]],
    peakPct: (Math.min(peakW, maxW) / maxW) * 100,
    endLabels: ["0", `${(maxW / 1000).toFixed(0)} kW`],
  });

  setReadout(
    readout,
    powerW >= 1000 ? (powerW / 1000).toFixed(2) : String(Math.round(powerW)),
    powerW >= 1000 ? "kW" : "W",
    pct < 35 ? "#4ade80" : pct < 70 ? "#fbbf24" : "#f87171"
  );

  animateArc(value, svg, lastPowerPct, pct);
  lastPowerPct = pct;

  // Meta row: voltage + 1-hour trend.
  const meta = document.createElement("div");
  meta.className = "lp-meta";
  const vol = (meter.channels || [])[0] && (meter.channels || [])[0].voltage;
  const volEl = document.createElement("span");
  volEl.textContent = vol != null ? `${Math.round(vol)} V` : "";
  meta.appendChild(volEl);

  const first = meter.history && meter.history.length > 1 ? meter.history[0].power : null;
  const trendEl = document.createElement("span");
  trendEl.className = "lp-trend";
  if (first != null) {
    const delta = Math.round(powerW - first);
    trendEl.textContent = `${delta >= 0 ? "▲ +" : "▼ "}${delta} W / 1 h`;
    trendEl.classList.add(delta >= 0 ? "up" : "down");
  }
  meta.appendChild(trendEl);
  wrap.appendChild(meta);

  return wrap;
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
  } else {
    setReadout(readout, String(Math.round(freq)), "Hz", pct < 40 ? "#60a5fa" : pct < 75 ? "#a78bfa" : "#c084fc");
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
