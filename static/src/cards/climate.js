// Climate overview card: indoor temperature per room + bathroom
// (ventilation) temperature vs. outdoor temperature, over the last 24h.
// Not tied to a single device, so it's appended directly in render.js
// rather than going through the per-device card dispatcher.
import { expandedDetails } from "../state.js";

// render.js rebuilds every card (and thus every <canvas>) from scratch on
// each 5s poll, so a fresh canvas has no memory of what was last drawn.
// Cache the last fetched climate data here at module scope (survives the
// DOM rebuild) and draw from it immediately on (re)mount, so the chart
// never has a blank gap ("hiding") between polls while the fetch is in
// flight.
let climateCache = null;

const CLIMATE_CARD_KEY = "__climate__";
const ROOM_COLORS = ["#4caf50", "#e0a94a", "#8fbfe0", "#ff8fd1", "#6fe0c8"];
const BATHROOM_COLOR = "#c084fc";
const OUTDOOR_COLOR = "#888";
const COMPRESSOR_COLOR = "#ff6b6b";

export function climateCard() {
  const card = document.createElement("div");
  card.className = "device-card advanced waterheater-wide";

  const header = document.createElement("div");
  header.className = "advanced-header";

  const name = document.createElement("span");
  name.className = "device-name";
  name.textContent = "Climate";
  header.appendChild(name);
  card.appendChild(header);

  const detailsToggle = document.createElement("button");
  detailsToggle.className = "details-toggle";

  const details = document.createElement("div");
  details.className = "details-panel";
  const isExpanded = expandedDetails.has(CLIMATE_CARD_KEY);
  details.classList.toggle("hidden", !isExpanded);
  detailsToggle.textContent = isExpanded ? "Chart (last 24h) \u25b4" : "Chart (last 24h) \u25be";

  const canvas = document.createElement("canvas");
  canvas.className = "wh-chart";
  canvas.width = 520;
  canvas.height = 180;
  details.appendChild(canvas);

  const legend = document.createElement("div");
  legend.className = "wh-legend";
  details.appendChild(legend);

  if (isExpanded) {
    loadClimateChart(canvas, legend);
  }

  detailsToggle.addEventListener("click", () => {
    const hidden = details.classList.toggle("hidden");
    detailsToggle.textContent = hidden ? "Chart (last 24h) \u25be" : "Chart (last 24h) \u25b4";
    if (hidden) {
      expandedDetails.delete(CLIMATE_CARD_KEY);
    } else {
      expandedDetails.add(CLIMATE_CARD_KEY);
      loadClimateChart(canvas, legend);
    }
  });

  card.appendChild(detailsToggle);
  card.appendChild(details);

  return card;
}

async function loadClimateChart(canvas, legendEl) {
  // Draw immediately from whatever we last fetched, so a remounted
  // (rebuilt) card shows its chart instantly instead of going blank until
  // the network round-trip below completes.
  if (climateCache) {
    renderClimateChart(canvas, legendEl, climateCache);
  }

  let data;
  try {
    const res = await fetch("/api/climate/history?since=86400");
    if (!res.ok) return;
    data = await res.json();
  } catch (e) {
    return;
  }

  climateCache = data;
  renderClimateChart(canvas, legendEl, data);
}

function renderClimateChart(canvas, legendEl, data) {
  const rooms = Array.isArray(data.rooms) ? data.rooms : [];
  const bathroom = data.bathroom || null;
  const outdoor = Array.isArray(data.outdoor) ? data.outdoor : [];
  const compressor = data.compressor || null;
  const hasCompressor = compressor && Array.isArray(compressor.series) && compressor.series.length > 0;

  // Legend, built from whatever series actually came back.
  legendEl.innerHTML = "";
  rooms.forEach((room, i) => {
    const color = ROOM_COLORS[i % ROOM_COLORS.length];
    legendEl.appendChild(legendSwatch(color, room.name));
  });
  if (bathroom) legendEl.appendChild(legendSwatch(BATHROOM_COLOR, bathroom.name || "Bathroom"));
  if (outdoor.length > 0) legendEl.appendChild(legendSwatch(OUTDOOR_COLOR, "Outdoor"));
  if (hasCompressor) legendEl.appendChild(legendSwatch(COMPRESSOR_COLOR, "Compressor load %"));
  // Each room's target (setpoint) is drawn as a dashed step line in the room's
  // own colour (see drawStep below), so note it once in the legend.
  if (rooms.some((r) => Array.isArray(r.target) && r.target.length > 0)) {
    const wrap = document.createElement("span");
    const sw = document.createElement("span");
    sw.className = "lg lg-target";
    wrap.appendChild(sw);
    wrap.appendChild(document.createTextNode("target (dashed, per room)"));
    legendEl.appendChild(wrap);
  }

  const ctx = canvas.getContext("2d");
  const W = canvas.width;
  const H = canvas.height;
  ctx.clearRect(0, 0, W, H);
  ctx.fillStyle = "#232323";
  ctx.fillRect(0, 0, W, H);

  const allSeries = [
    ...rooms.map((r) => r.series || []),
    // include targets so a setpoint outside the measured temp range can't be
    // drawn off-plot
    ...rooms.map((r) => r.target || []),
    bathroom ? bathroom.series || [] : [],
    outdoor,
  ];
  const hasAny = allSeries.some((s) => s.length > 0) || hasCompressor;
  if (!hasAny) {
    ctx.fillStyle = "#888";
    ctx.font = "12px sans-serif";
    ctx.fillText("Not enough history yet - check back later.", 10, H / 2);
    return;
  }

  const now = Math.floor(Date.now() / 1000);
  const tMin = now - 24 * 3600;
  const tMax = now;
  const pad = { l: 32, r: hasCompressor ? 30 : 8, t: 8, b: 16 };
  const plotW = W - pad.l - pad.r;
  const plotH = H - pad.t - pad.b;

  const allValues = allSeries.flat().map((p) => p.v).filter((v) => v !== null && v !== undefined);
  let yMin = Math.min(...allValues);
  let yMax = Math.max(...allValues);
  if (!isFinite(yMin) || !isFinite(yMax)) {
    yMin = 0;
    yMax = 30;
  }
  yMin = Math.floor(yMin - 1);
  yMax = Math.ceil(yMax + 1);

  const xOf = (t) => pad.l + ((t - tMin) / (tMax - tMin)) * plotW;
  const yOf = (v) => pad.t + (1 - (v - yMin) / (yMax - yMin)) * plotH;
  // Compressor load is a 0-100% value, plotted on its own right-hand scale
  // rather than squeezed into the temperature range.
  const yOfPct = (v) => pad.t + (1 - v / 100) * plotH;

  // Y grid
  ctx.fillStyle = "#888";
  ctx.font = "10px sans-serif";
  ctx.strokeStyle = "#3a3a3a";
  ctx.lineWidth = 1;
  for (let g = 0; g <= 3; g++) {
    const v = yMin + (g / 3) * (yMax - yMin);
    const y = yOf(v);
    ctx.beginPath();
    ctx.moveTo(pad.l, y);
    ctx.lineTo(W - pad.r, y);
    ctx.stroke();
    ctx.fillText(`${Math.round(v)}`, 2, y + 3);
  }

  const drawSeries = (series, color, dashed, yMap) => {
    if (!series || series.length === 0) return;
    const yFn = yMap || yOf;
    ctx.strokeStyle = color;
    ctx.lineWidth = dashed ? 1.5 : 2;
    if (dashed) ctx.setLineDash([4, 3]);
    ctx.beginPath();
    let started = false;
    series.forEach((p) => {
      if (p.v === null || p.v === undefined) return;
      const x = xOf(p.t);
      const y = yFn(p.v);
      if (!started) {
        ctx.moveTo(x, y);
        started = true;
      } else {
        ctx.lineTo(x, y);
      }
    });
    ctx.stroke();
    ctx.setLineDash([]);
  };

  // Target (setpoint) as a step line. The targetTemp series is change-only —
  // a row is written only when the value changes — so a plain lineTo would
  // connect the sparse change-points with long ramps (the same artifact the
  // water heater setpoint line had). Hold each value flat until the next
  // change, then step, and extend the last value to the right edge so the
  // current target is visible up to now.
  const drawStep = (series, color) => {
    if (!series || series.length === 0) return;
    const pts = series.filter((p) => p.v !== null && p.v !== undefined);
    if (pts.length === 0) return;
    ctx.strokeStyle = color;
    ctx.setLineDash([5, 3]);
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    ctx.moveTo(xOf(pts[0].t), yOf(pts[0].v));
    for (let i = 1; i < pts.length; i++) {
      ctx.lineTo(xOf(pts[i].t), yOf(pts[i - 1].v)); // hold the previous value
      ctx.lineTo(xOf(pts[i].t), yOf(pts[i].v)); // step to the new value
    }
    ctx.lineTo(xOf(tMax), yOf(pts[pts.length - 1].v)); // extend current value to right edge
    ctx.stroke();
    ctx.setLineDash([]);
  };

  rooms.forEach((room, i) => drawSeries(room.series, ROOM_COLORS[i % ROOM_COLORS.length], false));
  // Each room's target: dashed, in the room's own colour, so solid = actual
  // temperature and dashed = the setpoint that governed it (step function).
  rooms.forEach((room, i) => drawStep(room.target, ROOM_COLORS[i % ROOM_COLORS.length]));
  if (bathroom) drawSeries(bathroom.series, BATHROOM_COLOR, false);
  drawSeries(outdoor, OUTDOOR_COLOR, true);
  if (hasCompressor) drawSeries(compressor.series, COMPRESSOR_COLOR, false, yOfPct);

  // X axis: hour marks
  ctx.fillStyle = "#888";
  for (let h = 0; h <= 24; h += 6) {
    const t = tMin + (h / 24) * (tMax - tMin);
    const x = xOf(t);
    ctx.fillText(`-${24 - h}h`, x - 8, H - 4);
  }

  // Right-hand axis labels for the compressor load percentage scale.
  if (hasCompressor) {
    ctx.fillStyle = COMPRESSOR_COLOR;
    ctx.font = "10px sans-serif";
    [0, 50, 100].forEach((pct) => {
      const y = yOfPct(pct);
      ctx.fillText(`${pct}`, W - pad.r + 4, y + 3);
    });
  }
}

function legendSwatch(color, label) {
  const wrap = document.createElement("span");
  const swatch = document.createElement("span");
  swatch.className = "lg";
  swatch.style.background = color;
  wrap.appendChild(swatch);
  wrap.appendChild(document.createTextNode(label));
  return wrap;
}
