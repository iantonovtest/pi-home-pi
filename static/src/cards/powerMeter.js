// Power meter device card + daily kWh comparison chart + power bar chart.
import { expandedDetails } from "../state.js";
import { relocateButton } from "../networkScan.js";

// render.js rebuilds every card (and thus every <canvas>) from scratch on
// each 5s poll, so caching a "last drawn" signature on the canvas itself is
// useless - it's a brand new blank node every time. Instead, cache the last
// fetched chart data here at module scope (survives the DOM rebuild) and
// draw from it immediately on (re)mount, before the network fetch resolves,
// so the chart never has a blank gap ("hiding") between polls.
const energyProfileCache = new Map();
// Same idea for the water heater's usage summary line shown on this card.
const waterHeaterUsageCache = new Map();

export function powerMeterCard(device, deviceMap = new Map()) {
  const card = document.createElement("div");
  card.className = "device-card advanced waterheater-wide";

  const header = document.createElement("div");
  header.className = "advanced-header";

  const name = document.createElement("span");
  name.className = "device-name";
  name.textContent = device.name;

  const badge = document.createElement("span");
  badge.className = "mode-badge";
  badge.style.background = device.on ? "#2d5a2d" : "#5a2d2d";
  badge.textContent = device.on ? "ONLINE" : "OFFLINE";

  header.appendChild(name);
  header.appendChild(badge);
  card.appendChild(header);

  if (!device.on) {
    const off = document.createElement("div");
    off.className = "sensors";
    off.textContent = "Meter unreachable";
    card.appendChild(off);
    const relocBtn = relocateButton(device);
    if (relocBtn) card.appendChild(relocBtn);
    return card;
  }

  // Big total power readout
  const totalRow = document.createElement("div");
  totalRow.className = "temp-display";
  totalRow.style.textAlign = "left";
  totalRow.textContent = `${device.totalPower ?? "--"} W`;
  card.appendChild(totalRow);

  // "Since 0:00 today" headline, fetched lazily (see below).
  const todayRow = document.createElement("div");
  todayRow.className = "sensors";
  todayRow.textContent = "Today: loading...";
  card.appendChild(todayRow);

  const costRow = document.createElement("div");
  costRow.className = "sensors";
  costRow.textContent = "Cost: loading...";
  card.appendChild(costRow);

  const monthCostRow = document.createElement("div");
  monthCostRow.className = "sensors";
  monthCostRow.textContent = "Month cost: loading...";
  card.appendChild(monthCostRow);

  const monthCompareRow = document.createElement("div");
  monthCompareRow.className = "sensors";
  monthCompareRow.textContent = "vs last month: loading...";
  card.appendChild(monthCompareRow);

  const usageRow = document.createElement("div");
  usageRow.className = "sensors";
  usageRow.textContent = "HVAC: loading...";
  card.appendChild(usageRow);

  const waterHeaterRow = document.createElement("div");
  waterHeaterRow.className = "sensors";
  waterHeaterRow.textContent = "Water heater: loading...";
  card.appendChild(waterHeaterRow);

  // render.js rebuilds this whole card from scratch every 5s poll, so
  // without this these rows would flash back to "...loading..." every
  // single cycle even though we already have last-known-good data cached
  // from the previous mount. Paint from cache immediately, synchronously,
  // before the async re-fetch further down updates them again if needed.
  const cachedEnergy = energyProfileCache.get(device.id);
  if (cachedEnergy) {
    formatTodayEnergy(cachedEnergy, todayRow, costRow, monthCostRow, monthCompareRow);
  }

  // Recent power bar chart should stay visible at a glance.
  if (device.history && device.history.length > 1) {
    const chartLabel = document.createElement("div");
    chartLabel.className = "control-label";
    chartLabel.textContent = "Power (recent)";
    card.appendChild(chartLabel);

    const chart = document.createElement("div");
    chart.className = "bar-chart";

    const maxPower = Math.max(...device.history.map((h) => h.power), 1);
    device.history.forEach((h) => {
      const bar = document.createElement("div");
      bar.className = "bar";
      const pct = Math.max(2, (h.power / maxPower) * 100);
      bar.style.height = pct + "%";
      bar.title = `${h.power} W`;
      chart.appendChild(bar);
    });
    card.appendChild(chart);

    const scale = document.createElement("div");
    scale.className = "bar-chart-scale";
    scale.textContent = `0 – ${Math.round(maxPower)} W`;
    card.appendChild(scale);
  }

  // Per-channel details. Channel 2 (index 1) is unused on this meter, so
  // it's hidden - only show the actively-clamped channel.
  (device.channels || []).filter((ch) => ch.index === 0).forEach((ch) => {
    const chRow = document.createElement("div");
    chRow.className = "sensors";
    const parts = [];
    if (ch.voltage !== undefined && ch.voltage !== null) parts.push(`${ch.voltage.toFixed ? ch.voltage.toFixed(0) : ch.voltage} V`);
    if (ch.totalKwh !== undefined && ch.totalKwh !== null) parts.push(`${ch.totalKwh} kWh total`);
    chRow.textContent = parts.join("  •  ");
    card.appendChild(chRow);
  });

  // Bar chart of recent total-power history — tucked into the same
  // collapsible details section as the daily kWh chart (see below), so it
  // isn't shown by default.

  // Daily kWh comparison (today / yesterday / average), tucked into a
  // collapsible details section like the water heater's chart — it's a
  // cheap DB query (not a network round-trip to the device), but no point
  // paying even that cost on every 5s poll unless it's actually open.
  const detailsToggle = document.createElement("button");
  detailsToggle.className = "details-toggle";

  const details = document.createElement("div");
  details.className = "details-panel";
  const isExpanded = expandedDetails.has(device.id);
  details.classList.toggle("hidden", !isExpanded);
  detailsToggle.textContent = isExpanded ? "Charts \u25b4" : "Charts \u25be";

  const energyChartLabel = document.createElement("div");
  energyChartLabel.className = "control-label";
  energyChartLabel.textContent = "Daily kWh (today / yesterday / average)";
  details.appendChild(energyChartLabel);

  const energyCanvas = document.createElement("canvas");
  energyCanvas.className = "wh-chart";
  energyCanvas.width = 520;
  energyCanvas.height = 160;
  details.appendChild(energyCanvas);

  const energyLegend = document.createElement("div");
  energyLegend.className = "wh-legend";
  energyLegend.innerHTML =
    '<span class="lg lg-today"></span>Today' +
    '<span class="lg lg-yesterday"></span>Yesterday' +
    '<span class="lg lg-avg"></span>Average';
  details.appendChild(energyLegend);

  if (isExpanded) {
    loadEnergyProfile(device.id, energyCanvas, todayRow, costRow, monthCostRow, monthCompareRow);
  } else {
    // Collapsed: fetch just the headline rows (cheap DB query) and populate
    // the shared cache so the next mount paints from it instead of flashing
    // "loading..." (this was the collapsed-vs-expanded asymmetry).
    fetchTodayEnergyTotal(device.id, todayRow, costRow, monthCostRow, monthCompareRow);
  }

  detailsToggle.addEventListener("click", () => {
    const hidden = details.classList.toggle("hidden");
    detailsToggle.textContent = hidden ? "Charts \u25be" : "Charts \u25b4";
    if (hidden) {
      expandedDetails.delete(device.id);
    } else {
      expandedDetails.add(device.id);
      loadEnergyProfile(device.id, energyCanvas, todayRow, costRow, monthCostRow, monthCompareRow);
    }
  });

  card.appendChild(detailsToggle);
  card.appendChild(details);

  updateUsageRow(usageRow, deviceMap);
  loadWaterHeaterUsage(waterHeaterRow, deviceMap);

  return card;
}

function formatTodayEnergy(data, todayRowEl, costRowEl, monthCostRowEl, monthCompareRowEl) {
  if (data.todayTotalKwh === null || data.todayTotalKwh === undefined) {
    todayRowEl.textContent = "Today: collecting data...";
    if (costRowEl) costRowEl.textContent = "Cost: --";
    return;
  }
  const partialNote = data.todayTotalPartial ? " (partial - collecting since today)" : " (since 0:00)";
  todayRowEl.textContent = `Today: ${data.todayTotalKwh.toFixed(2)} kWh${partialNote}`;
  if (costRowEl) {
    const dayCost = data.todayCostEur;
    costRowEl.textContent = dayCost !== null && dayCost !== undefined ? `Cost: ${dayCost.toFixed(2)} EUR today` : "Cost: --";
  }
  if (monthCostRowEl) {
    const monthCost = data.monthCostEur;
    monthCostRowEl.textContent = monthCost !== null && monthCost !== undefined ? `Month cost: ${monthCost.toFixed(2)} EUR` : "Month cost: --";
  }
  if (monthCompareRowEl) {
    monthCompareRowEl.textContent = formatMonthComparison(data);
  }
}

function formatMonthComparison(data) {
  const curKwh = data.monthTotalKwh;
  const prevSameRangeKwh = data.previousMonthToDateKwh;
  const prevTotalKwh = data.previousMonthTotalKwh;
  const prevTotalCost = data.previousMonthTotalCostEur;
  const partialNote = data.previousMonthDataPartial ? " (partial history)" : "";

  if (curKwh === null || curKwh === undefined) {
    return "vs last month: --";
  }

  const parts = [];
  if (prevSameRangeKwh !== null && prevSameRangeKwh !== undefined) {
    const diffPct = prevSameRangeKwh > 0 ? Math.round(((curKwh - prevSameRangeKwh) / prevSameRangeKwh) * 100) : null;
    const diffText = diffPct === null ? "" : ` (${diffPct >= 0 ? "+" : ""}${diffPct}%)`;
    parts.push(`So far: ${curKwh.toFixed(1)} kWh vs ${prevSameRangeKwh.toFixed(1)} kWh same days last month${diffText}`);
  } else {
    parts.push(`So far: ${curKwh.toFixed(1)} kWh (no data for last month yet)`);
  }
  if (prevTotalKwh !== null && prevTotalKwh !== undefined) {
    const costText = prevTotalCost !== null && prevTotalCost !== undefined ? `, ${prevTotalCost.toFixed(2)} EUR` : "";
    parts.push(`Last month total: ${prevTotalKwh.toFixed(1)} kWh${costText}${partialNote}`);
  }
  return parts.join("  •  ");
}

async function fetchTodayEnergyTotal(deviceId, todayRowEl, costRowEl, monthCostRowEl, monthCompareRowEl) {
  const paint = (fn) => { if (todayRowEl && todayRowEl.isConnected) fn(); };
  try {
    const res = await fetch(`/api/devices/${deviceId}/energy-profile`);
    if (!res.ok) {
      paint(() => {
        todayRowEl.textContent = "Today: --";
        if (costRowEl) costRowEl.textContent = "Cost: --";
        if (monthCostRowEl) monthCostRowEl.textContent = "Month cost: --";
        if (monthCompareRowEl) monthCompareRowEl.textContent = "vs last month: --";
      });
      return;
    }
    const data = await res.json();
    // KEY FIX: the collapsed path now populates the shared cache too, so every
    // subsequent mount paints the last-known-good value synchronously instead
    // of sitting on "loading...". (Before, only loadEnergyProfile — the
    // expanded path — cached, which is why expanding "fixed" it.)
    energyProfileCache.set(deviceId, data);
    paint(() => formatTodayEnergy(data, todayRowEl, costRowEl, monthCostRowEl, monthCompareRowEl));
  } catch (e) {
    paint(() => {
      todayRowEl.textContent = "Today: --";
      if (costRowEl) costRowEl.textContent = "Cost: --";
      if (monthCostRowEl) monthCostRowEl.textContent = "Month cost: --";
      if (monthCompareRowEl) monthCompareRowEl.textContent = "vs last month: --";
    });
  }
}

async function loadEnergyProfile(deviceId, canvas, todayRowEl, costRowEl, monthCostRowEl, monthCompareRowEl) {
  // Draw immediately from whatever we last fetched for this device, so a
  // remounted (rebuilt) card shows its chart instantly instead of going
  // blank until the network round-trip below completes.
  const cached = energyProfileCache.get(deviceId);
  if (cached) {
    formatTodayEnergy(cached, todayRowEl, costRowEl, monthCostRowEl, monthCompareRowEl);
    renderEnergyChart(canvas, cached);
  }

  let data;
  try {
    const res = await fetch(`/api/devices/${deviceId}/energy-profile`);
    if (!res.ok) return;
    data = await res.json();
  } catch (e) {
    return;
  }

  energyProfileCache.set(deviceId, data);

  // Only touch elements that are still in the DOM — render() rebuilds every
  // card on each poll, so a slow fetch can resolve after the canvas/rows it
  // captured have been replaced by a fresh mount (which already painted from
  // cache).
  if (todayRowEl && todayRowEl.isConnected) {
    formatTodayEnergy(data, todayRowEl, costRowEl, monthCostRowEl, monthCompareRowEl);
  }
  if (canvas && canvas.isConnected) {
    renderEnergyChart(canvas, data);
  }
}

function renderEnergyChart(canvas, data) {
  const ctx = canvas.getContext("2d");
  const W = canvas.width;
  const H = canvas.height;

  ctx.clearRect(0, 0, W, H);
  ctx.fillStyle = "#232323";
  ctx.fillRect(0, 0, W, H);

  const hasAny = [data.today, data.yesterday, data.average].some(
    (s) => s && s.some((v) => v !== null && v !== undefined)
  );
  if (!hasAny) {
    ctx.fillStyle = "#888";
    ctx.font = "12px sans-serif";
    ctx.fillText("Not enough history yet - check back after a full day.", 10, H / 2);
    return;
  }

  const pad = { l: 34, r: 8, t: 8, b: 16 };
  const plotW = W - pad.l - pad.r;
  const plotH = H - pad.t - pad.b;

  const allValues = [data.today, data.yesterday, data.average]
    .flat()
    .filter((v) => v !== null && v !== undefined);
  const yMax = Math.max(...allValues, 0.1) * 1.15;

  const xOf = (hour) => pad.l + (hour / 24) * plotW;
  const yOf = (v) => pad.t + (1 - v / yMax) * plotH;

  // Y grid
  ctx.fillStyle = "#888";
  ctx.font = "10px sans-serif";
  ctx.strokeStyle = "#3a3a3a";
  ctx.lineWidth = 1;
  for (let g = 0; g <= 2; g++) {
    const v = (g / 2) * yMax;
    const y = yOf(v);
    ctx.beginPath();
    ctx.moveTo(pad.l, y);
    ctx.lineTo(W - pad.r, y);
    ctx.stroke();
    ctx.fillText(v.toFixed(2), 2, y + 3);
  }

  const drawSeries = (series, color, dashed) => {
    if (!series || series.length === 0) return;
    ctx.strokeStyle = color;
    ctx.lineWidth = 2;
    if (dashed) ctx.setLineDash([4, 3]);
    ctx.beginPath();
    let started = false;
    series.forEach((v, hour) => {
      if (v === null || v === undefined) return;
      const x = xOf(hour + 0.5);
      const y = yOf(v);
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

  drawSeries(data.average, "#8fbfe0", true);
  drawSeries(data.yesterday, "#e0a94a", false);
  drawSeries(data.today, "#4caf50", false);

  // X axis hour marks
  ctx.fillStyle = "#888";
  for (let h = 0; h <= 24; h += 6) {
    ctx.fillText(`${h}h`, xOf(h) - 6, H - 4);
  }
}

function updateUsageRow(usageRowEl, deviceMap) {
  let hvacText = null;

  for (const device of deviceMap.values()) {
    if (device.cardType === "aircon" && device.compressorFreq !== undefined && device.compressorFreq !== null) {
      const today = device.todayEnergyKwhEstimate;
      const week = device.weekEnergyKwhEstimate;
      hvacText = `HVAC outdoor unit: ${today !== null && today !== undefined ? today.toFixed(2) : "--"} kWh today, ${week !== null && week !== undefined ? week.toFixed(2) : "--"} kWh week`;
      break;
    }
  }

  usageRowEl.textContent = hvacText || "HVAC: --";
}

async function loadWaterHeaterUsage(usageRowEl, deviceMap) {
  const heater = [...deviceMap.values()].find((d) => d.cardType === "waterheater");
  if (!heater) return;

  // Same instant-paint-from-cache treatment as the energy profile above.
  const cached = waterHeaterUsageCache.get(heater.id);
  if (cached) {
    renderWaterHeaterUsage(usageRowEl, cached);
  }

  try {
    const res = await fetch(`/api/devices/${heater.id}/waterheater/usage`);
    if (!res.ok) return;
    const data = await res.json();
    waterHeaterUsageCache.set(heater.id, data);
    renderWaterHeaterUsage(usageRowEl, data);
  } catch (e) {
    if (!cached) usageRowEl.textContent = "Water heater: --";
  }
}

function renderWaterHeaterUsage(usageRowEl, data) {
  const history = Array.isArray(data.history) ? data.history : [];
  const today = history.find((d) => Number(d.daysAgo) === 0) || history[0];
  const week = history.reduce((sum, d) => {
    const kwh = Number(d.kWh);
    return Number.isFinite(kwh) ? sum + kwh : sum;
  }, 0);
  const todayKwh = today ? Number(today.kWh) : NaN;
  usageRowEl.textContent = `Water heater: ${Number.isFinite(todayKwh) ? todayKwh.toFixed(3) : "--"} kWh today, ${week.toFixed(3)} kWh 7d`;
}
