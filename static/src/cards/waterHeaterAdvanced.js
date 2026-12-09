// Water Heater Advanced — learned weekly hot-water usage + generated
// weekly schedule. Server endpoint does the heavy lifting; this card
// renders it. Three learning bases, switchable in the header:
//   temp    — draw sessions from tank tempC drops (grid = ΔT per
//             occurrence; boost offset from the learned reheat rate)
//   element — heaterOn on-minutes per occurrence
//   nn      — pure-Python NN trained on draw history (grid = learned
//             draw probability per 15-min weekday/hour bucket)
// The controller only holds 6 fixed daily slots, so the generated
// per-weekday schedule is applied one day at a time.

const DOW_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const DOW_FULL = ["Monday", "Tuesday", "Wednesday", "Thursday",
                  "Friday", "Saturday", "Sunday"];
const CACHE_TTL_MS = 10 * 60 * 1000;
const weeklyCache = {}; // {deviceId|basis: {at, data}}
// Basis the user last selected per device — the card is rebuilt on every
// auto-refresh, so without this the toggle snaps back to "temp".
const chosenBasis = {}; // {deviceId: "temp" | "element" | "nn"}
function getBasis(deviceId) {
  if (chosenBasis[deviceId]) return chosenBasis[deviceId];
  try {
    const v = localStorage.getItem("wha_basis_" + deviceId);
    if (v === "temp" || v === "element" || v === "nn") return v;
  } catch (e) { /* storage unavailable */ }
  return "temp";
}
function setBasis(deviceId, b) {
  chosenBasis[deviceId] = b;
  try { localStorage.setItem("wha_basis_" + deviceId, b); } catch (e) { /* ignore */ }
}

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
  if (data.gridKind === "dTC") return "°C dropped per occurrence";
  if (data.gridKind === "drawProb") return "P(draw)";
  return "min on per occurrence";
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
      const detail = data.gridKind === "drawProb"
        ? `${(100 * v).toFixed(1)}% draw probability (learned)`
        : `${v.toFixed(1)} ${unitLabel(data)} (avg of ${data.dowSeen[dow]} days)`;
      cell.title = `${DOW_FULL[dow]} ${String(h).padStart(2, "0")}:00 — ${detail}`;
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

function renderPush(card, data, deviceId) {
  const row = document.createElement("div");
  row.className = "wfa-row wfa-pushrow";
  const lab = document.createElement("span");
  lab.className = "wfa-rowlab";
  lab.textContent = "Push to controller";
  row.appendChild(lab);
  const todayIdx = (new Date().getDay() + 6) % 7; // Mon-first
  const b = document.createElement("button");
  b.className = "wfa-pushbtn";
  b.type = "button";
  b.textContent = "push today";
  b.title = "Push today's learned slots and enable schedule mode";
  b.onclick = () => pushDay(card, deviceId, todayIdx, data.basis);
  row.appendChild(b);
  const lp = data.lastPush;
  const st = document.createElement("span");
  st.className = "wfa-dim wfa-pushinfo";
  if (lp) {
    const d = new Date(lp.ts * 1000);
    const p2 = (n) => String(n).padStart(2, "0");
    const stamp = `${p2(d.getDate())}.${p2(d.getMonth() + 1)} ${p2(d.getHours())}:${p2(d.getMinutes())}`;
    st.textContent = `last: ${stamp} ${lp.day} (${lp.source}) · ` +
      lp.slots.map(([h, m, sp]) => `${p2(h)}:${p2(m)}→${sp}°`).join("  ");
  } else {
    st.textContent = "no push yet · daily auto-push at 00:05";
  }
  row.appendChild(st);
  card.appendChild(row);
}

// Learned-NN row: when the model was last trained + a button that
// retrains it on the Pi (background thread, ~10-25 min on the Pi 3).
// Polls the status endpoint while a run is in flight and refreshes the
// card when it finishes. Retraining only rewrites the weights — nothing
// is ever pushed to the controller.
let retrainTimer = null;
function renderRetrain(card, deviceId) {
  if (retrainTimer) { clearInterval(retrainTimer); retrainTimer = null; }
  const row = document.createElement("div");
  row.className = "wfa-row wfa-retrainrow";
  const lab = document.createElement("span");
  lab.className = "wfa-rowlab";
  lab.textContent = "Learned NN model";
  row.appendChild(lab);
  const st = document.createElement("span");
  st.className = "wfa-dim wfa-pushinfo";
  st.textContent = "\u2026";
  row.appendChild(st);
  const b = document.createElement("button");
  b.className = "wfa-pushbtn";
  b.type = "button";
  b.textContent = "retrain NN";
  b.title = "Retrain on the Pi from the last 84 days of tank-temperature " +
    "history (takes ~10-25 min on the Pi). Only rewrites the weights — " +
    "nothing is pushed to the controller.";
  row.appendChild(b);
  const bar = document.createElement("div");
  bar.className = "wfa-retrainbar";
  bar.style.display = "none";
  const fill = document.createElement("i");
  bar.appendChild(fill);
  row.appendChild(bar);
  card.appendChild(row);

  const poll = () => {
    retrainTimer = null;
    if (!card.isConnected) return;
    fetch(`/api/devices/${deviceId}/waterheater/retrain`,
          { cache: "no-store" })
      .then((r) => (r.ok ? r.json() : {}))
      .then((j) => {
        if (!card.isConnected) return;
        if (j.status === undefined) {
          st.textContent = "retrain status unavailable";
          return;
        }
        const p2 = (n) => String(n).padStart(2, "0");
        const running = j.status === "running";
        let txt;
        if (running) {
          const d = new Date((j.startedAt || 0) * 1000);
          const pct = (typeof j.progress === "number")
            ? Math.round(j.progress) : null;
          const ep = (typeof j.epoch === "number" && j.epochs)
            ? ` ${j.epoch}/${j.epochs} ` : " ";
          txt = `retraining\u2026 ` + (pct !== null ? `${pct}%${ep}\u00b7 ` : "") +
            `started ${p2(d.getHours())}:${p2(d.getMinutes())}`;
          bar.style.display = "";
          fill.style.width = (pct !== null ? pct : 0) + "%";
        } else {
          bar.style.display = "none";
          const m = j.model || {};
          if (!m.trainedAt) {
            txt = "no model info";
          } else {
            const d = new Date(m.trainedAt * 1000);
            const stamp = `${p2(d.getDate())}.${p2(d.getMonth() + 1)} ` +
              `${p2(d.getHours())}:${p2(d.getMinutes())}`;
            txt = `trained ${stamp} \u00b7 val BCE ${m.valBce ?? "?"} \u00b7 ` +
              `${m.nBuckets ?? "?"} buckets / ${m.days ?? "?"} d`;
            const lr = j.lastRun;
            if (lr && !lr.ok) txt += " \u00b7 last retrain FAILED";
            else if (lr && lr.ok) {
              const d2 = new Date(lr.ts * 1000);
              txt += ` \u00b7 last retrain ${p2(d2.getDate())}.${p2(d2.getMonth() + 1)}`;
            }
          }
        }
        st.textContent = txt;
        b.disabled = running;
        const wasRunning = b.dataset.running === "1";
        b.dataset.running = running ? "1" : "0";
        if (running) {
          retrainTimer = setInterval(poll, 5000);
        } else if (wasRunning) {
          // a retrain just finished — show the new weights right away
          delete weeklyCache[deviceId + "|nn"];
          loadFor(card, deviceId, "nn");
        }
      })
      .catch(() => { st.textContent = "retrain status unavailable"; });
  };

  b.onclick = async () => {
    if (b.disabled) return;
    b.disabled = true;
    try {
      const r = await fetch(`/api/devices/${deviceId}/waterheater/retrain`,
                            { method: "POST" });
      const j = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(j.error || "HTTP " + r.status);
    } catch (e) {
      alert("Retrain failed to start: " + (e.message || e));
      b.disabled = false;
      return;
    }
    poll();
  };
  // The card is built BEFORE it is appended to the container (render.js),
  // so a synchronous poll() would bail on the isConnected guard and the
  // row would sit at "…" forever. Defer one tick: by then the append has
  // happened and the first fetch lands on a connected card.
  setTimeout(poll, 0);
}

function renderWeekly(card, data, deviceId) {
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
    const pb = document.createElement("button");
    pb.className = "wfa-pushbtn";
    pb.type = "button";
    pb.textContent = "push";
    pb.title = `Push ${day.name}'s slots to the controller (schedule mode on)`;
    pb.onclick = () => pushDay(card, deviceId, day.dow, data.basis);
    row.appendChild(pb);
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
  if (data.basis === "nn") {
    return `learned NN (draw probability, pure-Python) · ${base}`;
  }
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
  [["temp", "Water Draws"], ["element", "Element Time"],
   ["nn", "Learned NN"]].forEach(([b, label]) => {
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
  renderPush(card, data, deviceId);
  if (data.basis === "nn") renderRetrain(card, deviceId);
  renderWeekly(card, data, deviceId);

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
    "an auto-push swaps in each day's learned slots at 00:05, and the push " +
    "buttons do it on demand. " +
    "\u2713 = matches current schedule.";
  card.appendChild(note);
}

function fetchLastPush(deviceId) {
  return fetch(`/api/devices/${deviceId}/waterheater/weekly/apply`,
               { cache: "no-store" })
    .then((r) => (r.ok ? r.json() : {}))
    .then((j) => j.lastPush || null);
}

function loadFor(card, deviceId, basis) {
  setBasis(deviceId, basis);
  const key = deviceId + "|" + basis;
  const hit = weeklyCache[key];
  if (hit && Date.now() - hit.at < CACHE_TTL_MS) {
    renderInto(card, hit.data, deviceId);
    return;
  }
  fetch(`/api/devices/${deviceId}/waterheater/weekly?basis=${basis}`,
        { cache: "no-store" })
    .then((r) => r.json())
    .then((data) => fetchLastPush(deviceId)
      .then((lastPush) => { data.lastPush = lastPush; })
      .catch(() => { data.lastPush = null; })
      .then(() => {
        weeklyCache[key] = { at: Date.now(), data };
        if (card.isConnected) renderInto(card, data, deviceId);
      }))
    .catch(() => { /* keep current view */ });
}

async function pushDay(card, deviceId, dow, basis) {
  const name = DOW_FULL[dow] || "today";
  if (!confirm(`Push ${name}'s learned slots to the controller?\n` +
    "This replaces all 6 fixed slots and turns schedule mode ON.")) return;
  const btns = card.querySelectorAll(".wfa-pushbtn");
  btns.forEach((b) => (b.disabled = true));
  try {
    const r = await fetch(`/api/devices/${deviceId}/waterheater/weekly/apply`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ dow, basis }),
    });
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(data.error || "HTTP " + r.status);
  } catch (e) {
    alert("Push failed: " + (e.message || e));
  } finally {
    btns.forEach((b) => (b.disabled = false));
    delete weeklyCache[deviceId + "|" + basis];
    loadFor(card, deviceId, basis);
  }
}

export function waterHeaterAdvancedCard(device) {
  const card = document.createElement("div");
  const deviceId = device.id;
  const basis = getBasis(deviceId); // user's last choice, not always "temp"

  const key = deviceId + "|" + basis;
  if (weeklyCache[key] && Date.now() - weeklyCache[key].at < CACHE_TTL_MS) {
    renderInto(card, weeklyCache[key].data, deviceId);
  } else {
    renderInto(card, {
      basis, gridKind: basis === "temp" ? "dTC" : basis === "nn" ? "drawProb" : "onMin",
      windowDays: 84, policy: { boost: 55, heavyBoost: 60, eco: 45 },
      grid: Array.from({ length: 7 }, () => Array(24).fill(0)),
      dowSeen: Array(7).fill(0),
      currentSlots: [],
      weekly: Array.from({ length: 7 }, (_, i) => ({
        name: DOW_FULL[i], slots: [] })),
    }, deviceId);
    loadFor(card, deviceId, basis);
  }
  return card;
}
