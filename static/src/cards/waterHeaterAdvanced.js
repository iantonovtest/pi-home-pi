// Water Heater Advanced — learned weekly hot-water usage + generated
// weekly schedule. Server endpoint does the heavy lifting (7x24 on-minute
// grid from ~12 weeks of heaterOn history, then per-weekday slot
// generation). This card renders it.

const DOW_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const DOW_FULL = ["Monday", "Tuesday", "Wednesday", "Thursday",
                  "Friday", "Saturday", "Sunday"];
const CACHE_TTL_MS = 10 * 60 * 1000;
let weeklyCache = null; // {at, data}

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
        `${v.toFixed(1)} min on per occurrence (avg of ${data.dowSeen[dow]} days)`;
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
    card.appendChild(row);
  });
}

function renderInto(card, data) {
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

  const meta = document.createElement("div");
  meta.className = "wfa-meta";
  meta.textContent = `learned from ${data.windowDays} days of heaterOn history · ` +
    `boost ${data.policy.boost}\u00b0 (heavy ${data.policy.heavyBoost}\u00b0), eco ${data.policy.eco}\u00b0`;
  header.appendChild(meta);
  card.appendChild(header);

  renderHeatmap(card, data);
  renderCurrent(card, data);
  renderWeekly(card, data);

  const note = document.createElement("div");
  note.className = "off-cycle-note";
  note.textContent =
    "The controller holds 6 fixed daily slots (no weekday awareness) — " +
    "apply a day's slots to match it, one day at a time. " +
    "\u2713 = matches current schedule.";
  card.appendChild(note);
}

export function waterHeaterAdvancedCard(device) {
  const card = document.createElement("div");

  const draw = (data) => {
    if (card.isConnected) renderInto(card, data);
  };

  if (weeklyCache && Date.now() - weeklyCache.at < CACHE_TTL_MS) {
    renderInto(card, weeklyCache.data);
  } else {
    renderInto(card, {
      windowDays: 84, policy: { boost: 55, heavyBoost: 60, eco: 45 },
      grid: Array.from({ length: 7 }, () => Array(24).fill(0)),
      dowSeen: Array(7).fill(0),
      currentSlots: [],
      weekly: Array.from({ length: 7 }, (_, i) => ({
        name: DOW_FULL[i], slots: [] })),
    });
    fetch(`/api/devices/${device.id}/waterheater/weekly`, { cache: "no-store" })
      .then((r) => r.json())
      .then((data) => {
        weeklyCache = { at: Date.now(), data };
        draw(data);
      })
      .catch(() => { /* keep the empty skeleton */ });
  }
  return card;
}
