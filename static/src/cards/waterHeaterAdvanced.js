// Water Heater Advanced — learned weekly hot-water usage + generated
// weekly schedule. Server endpoint does the heavy lifting; this card
// renders it. Two learning bases, switchable in the header:
//   temp    — draw sessions from tank tempC drops (grid = ΔT per
//             occurrence; boost offset from the learned reheat rate)
//   element — heaterOn on-minutes per occurrence
// The controller only holds 6 fixed daily slots, so the generated
// per-weekday schedule is applied one day at a time.

const DOW_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const DOW_FULL = ["Monday", "Tuesday", "Wednesday", "Thursday",
                  "Friday", "Saturday", "Sunday"];
const CACHE_TTL_MS = 10 * 60 * 1000;
const weeklyCache = {}; // {deviceId|basis: {at, data}}

const heatScale = (v, max) => {
  if (!v || max <= 0) return "rgba(224,169,74,0)";
  const a = 0.10 + 0.85 * Math.min(1, v / max);
  return `rgba(224,169,74,${a.toFixed(3)})`;
};

function fmtSlot(s) {
  const h = String(s.hour).padStart(2, "0");
  const m = String(s.minute ?? 0).padStart(2, "0");
  return `${h}:${m}`;
}

function slotChip(s, kind) {
  const el = document.createElement("span");
  el.className = "sched-chip wfa-chip wfa-chip-" + (kind || s.kind || "eco");
  el.textContent = `${fmtSlot(s)} \u2192 ${Math.round(s.setpoint)}\u00b0`;
  return el;
}

function sameSlots(a, b) {
  const norm = (list) => list
    .map((s) => `${s.hour}:${s.minute}:${Math.round(s.setpoint)}`)
    .sort()
    .join("|");
  return norm(a) === norm(b);
}

function unitLabel(data) {
  return data.gridKind === "dTC"
    ? "°C dropped per occurrence"
    : "min on per occurrence";
}

function renderHeatmap(card, data) {
  const max = Math.max(0.001, ...data.grid.flat());
  const grid = document.createElement("div");
  grid.className = "wfa-heat";
  // Corner + hour labels.
  const corner = document.createElement("div");
  corner.className = "wfa-heat-corner";
  grid.appendChild(corner);
  for (let h = 0; h < 24; h++) {
    const lab = document.createElement("div");
    lab.className = "wfa-heat-hlab";
    lab.textContent = h % 3 === 0 ? String(h).padStart(2, "0") : "";
    grid.appendChild(lab);
  }
  const today = new Date().getDay(); // 0=Sun -> 6
  const todayIdx = (today + 6) % 7;  // Mon-first
  for (let dow = 0; dow < 7; dow++) {
    const lab = document.createElement("div");
    lab.className = "wfa-heat-dlab" + (dow === todayIdx ? " today" : "");
    lab.textContent = DOW_NAMES[dow];
    grid.appendChild(lab);
    for (let h = 0; h < 24; h++) {
      const v = data.grid[dow][h];
      const cell = document.createElement("div");
      cell.className = "wfa-heat-cell";
      cell.style.background = heatScale(v, max);
      cell.title = `${DOW_FULL[dow]} ${String(h).padStart(2, "0")}:00 — ` +
        `${v.toFixed(1)} ${unitLabel(data)} ` +
        `(avg of ${data.dowSeen[dow]} days)`;
      grid.appendChild(cell);
    }
  }
  card.appendChild(grid);
}

function renderCurrent(card, data) {
  const row = document.createElement("div");
  row.className = "wfa-row";
  const lab = document.createElement("span");
  lab.className = "wfa-rowlab";
  lab.textContent = "Current (fixed, every day)";
  row.appendChild(lab);
  const chips = document.createElement("div");
  chips.className = "wfa-chips";
  const cur = data.currentSlots || [];
  if (cur.length === 0) {
    const span = document.createElement("span");
    span.className = "wfa-dim";
    span.textContent = "no enabled slots on the controller";
    chips.appendChild(span);
  } else {
    cur.forEach((s) => chips.appendChild(slotChip(s, "eco")));
  }
  row.appendChild(chips);
  card.appendChild(row);
}

function renderWeekly(card, data) {
  const cur = data.currentSlots || [];
  (data.weekly || []).forEach((day) => {
    const row = document.createElement("div");
    row.className = "wfa-row";
    const lab = document.createElement("span");
    lab.className = "wfa-rowlab";
    lab.textContent = day.name;
    row.appendChild(lab);
    const chips = document.createElement("div");
    chips.className = "wfa-chips";
    day.slots.forEach((s) => chips.appendChild(slotChip(s, s.kind)));
    row.appendChild(chips);
    const mark = document.createElement("span");
    mark.className = "wfa-mark" + (sameSlots(day.slots, cur) ? " same" : "");
    mark.title = sameSlots(day.slots, cur)
      ? "Matches the current controller schedule"
      : "Differs from the current controller schedule";
    mark.textContent = sameSlots(day.slots, cur) ? "\u2713" : "\u25b2";
    row.appendChild(mark);
    // temp basis: per-weekday draw stats after the mark
    if (day.draws != null) {
      const stat = document.createElement("span");
      stat.className = "wfa-dim wfa-drawstat";
      stat.textContent = `${day.draws} draws` +
        (day.avgRecMin != null
          ? ` · reheat ${Math.round(day.avgRecMin)} min` : "") +
        ` · ${day.totalMin.toFixed(0)}°C/occ`;
      row.appendChild(stat);
    }
    card.appendChild(row);
  });
}

function metaText(data) {
  if (data.sessions == null && data.basis === "temp") return "loading…";
  const p = data.policy;
  const base = `boost ${p.boost}\u00b0 (heavy ${p.heavyBoost}\u00b0), eco ${p.eco}\u00b0`;
  if (data.basis === "element") {
    return `learned from ${data.windowDays} days of heaterOn history · ${base}`;
  }
  return `${data.sessions} draws / ${data.windowDays} d · ` +
    `${data.sessionsPerDay} draws/day · ` +
    (data.avgRecoveryMin != null
      ? `avg reheat ${Math.round(data.avgRecoveryMin)} min · ` : "") +
    base;
}

function renderInto(card, data, deviceId) {
  card.innerHTML = "";
  card.className = "device-card advanced water-heater-advanced";

  const header = document.createElement("div");
  header.className = "device-card-header";
  const title = document.createElement("div");
  title.className = "device-title-row";
  const h = document.createElement("h3");
  h.textContent = "Water Heater Advanced";
  title.appendChild(h);
  const badge = document.createElement("span");
  badge.className = "device-badge off";
  badge.textContent = "LEARNED";
  title.appendChild(badge);
  header.appendChild(title);

  // basis toggle
  const toggle = document.createElement("div");
  toggle.className = "wfa-toggle";
  [["temp", "Water Draws"], ["element", "Element Time"]].forEach(([b, label]) => {
    const btn = document.createElement("button");
    btn.className = "wfa-toggle-btn" + (data.basis === b ? " active" : "");
    btn.textContent = label;
    btn.type = "button";
    btn.onclick = () => loadFor(card, deviceId, b);
    toggle.appendChild(btn);
  });
  header.appendChild(toggle);

  const meta = document.createElement("div");
  meta.className = "wfa-meta";
  meta.textContent = metaText(data);
  header.appendChild(meta);
  card.appendChild(header);

  renderHeatmap(card, data);
  renderCurrent(card, data);
  renderWeekly(card, data);

  if (data.method) {
    const m = document.createElement("div");
    m.className = "wfa-dim wfa-method";
    m.textContent = data.method;
    card.appendChild(m);
  }

  const note = document.createElement("div");
  note.className = "off-cycle-note";
  note.textContent =
    "The controller holds 6 fixed daily slots (no weekday awareness) — " +
    "apply a day's slots to match it, one day at a time. " +
    "\u2713 = matches current schedule.";
  card.appendChild(note);
}

function loadFor(card, deviceId, basis) {
  const key = deviceId + "|" + basis;
  const hit = weeklyCache[key];
  if (hit && Date.now() - hit.at < CACHE_TTL_MS) {
    renderInto(card, hit.data);
    return;
  }
  fetch(`/api/devices/${deviceId}/waterheater/weekly?basis=${basis}`,
        { cache: "no-store" })
    .then((r) => r.json())
    .then((data) => {
      weeklyCache[key] = { at: Date.now(), data };
      if (card.isConnected) renderInto(card, data, deviceId);
    })
    .catch(() => { /* keep current view */ });
}

export function waterHeaterAdvancedCard(device) {
  const card = document.createElement("div");
  const deviceId = device.id;

  const key = deviceId + "|temp"; // default basis
  if (weeklyCache[key] && Date.now() - weeklyCache[key].at < CACHE_TTL_MS) {
    renderInto(card, weeklyCache[key].data, deviceId);
  } else {
    renderInto(card, {
      basis: "temp", gridKind: "dTC",
      windowDays: 84, policy: { boost: 55, heavyBoost: 60, eco: 45 },
      grid: Array.from({ length: 7 }, () => Array(24).fill(0)),
      dowSeen: Array(7).fill(0),
      currentSlots: [],
      weekly: Array.from({ length: 7 }, (_, i) => ({
        name: DOW_FULL[i], slots: [] })),
    }, deviceId);
    loadFor(card, deviceId, "temp");
  }
  return card;
}
