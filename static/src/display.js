// DSI display (800x480) — polls /api/dashboard and /api/device-activity.
"use strict";

const $ = (id) => document.getElementById(id);
let since = 0;
let lastIo = null;

function setBar(barId, valueId, pct, suffix) {
  const bar = $(barId);
  if (pct == null) {
    $(valueId).textContent = "–";
    bar.style.width = "0%";
    bar.className = "tile-fill";
    return;
  }
  $(valueId).textContent = pct + (suffix || "%");
  bar.style.width = Math.min(100, Math.max(0, pct)) + "%";
  bar.className = "tile-fill" + (pct >= 85 ? " hot" : pct >= 65 ? " warm" : "");
}

function fmtBytes(n) {
  if (n == null) return "–";
  if (n >= 1073741824) return (n / 1073741824).toFixed(1) + " GB";
  if (n >= 1048576) return (n / 1048576).toFixed(1) + " MB";
  if (n >= 1024) return (n / 1024).toFixed(0) + " KB";
  return n + " B";
}

async function refreshMetrics() {
  try {
    const r = await fetch("/api/dashboard", { cache: "no-store" });
    const m = await r.json();
    setBar("cpu-bar", "cpu", m.cpuPercent);
    // Temperature: show °C, bar scaled to 80 °C max.
    const t = m.cpuTempC;
    $("temp").textContent = t == null ? "–" : t.toFixed(1) + " °C";
    $("temp-bar").style.width = t == null ? "0%" : Math.min(100, (t / 80) * 100) + "%";
    $("temp-bar").className = "tile-fill" + (t >= 70 ? " hot" : t >= 55 ? " warm" : "");
    setBar("mem-bar", "mem", m.memory.percent);
    $("mem").textContent = m.memory.percent + "%";
    setBar("sd-bar", "sd", m.disk.percent);
    $("ip").textContent = m.ipAddress;
    if (m.diskIo.readKbps != null && lastIo != null) {
      $("io").textContent =
        "↓ " + m.diskIo.readKbps + "  ↑ " + m.diskIo.writeKbps + " KiB/s";
    } else {
      $("io").textContent = "sampling…";
    }
    lastIo = m.diskIo;
  } catch (e) {
    // Keep last values; the service may be restarting.
  }
}

function fmtTime(ts) {
  const d = new Date(ts * 1000);
  return d.toTimeString().slice(0, 8);
}

async function refreshLog() {
  try {
    const url = "/api/device-activity?since=" + since;
    const r = await fetch(url, { cache: "no-store" });
    const data = await r.json();
    const entries = data.entries || [];
    if (!entries.length) return;
    since = entries[entries.length - 1].ts;
    const list = $("log");
    for (const e of entries) {
      const li = document.createElement("li");
      if (!e.ok) li.className = "err";
      const detail = e.detail ? " · " + e.detail : "";
      li.innerHTML =
        '<span class="t">' + fmtTime(e.ts) + "</span>" +
        '<span class="d">' + e.deviceId + "</span>" +
        e.action + (e.ok ? detail : " ✗ " + (e.error || "") + detail);
      list.insertBefore(li, list.firstChild);
    }
    while (list.children.length > 22) list.removeChild(list.lastChild);
  } catch (e) {
    // Keep last values.
  }
}

function tickClock() {
  const d = new Date();
  const hh = String(d.getHours()).padStart(2, "0");
  const mm = String(d.getMinutes()).padStart(2, "0");
  $("clock").textContent = hh + ":" + mm;
}

// --- Tabs: "System" (metrics + log) and "Home" (main dashboard iframe) ---

const TAB_HOME_SRC = "/";
let activeTab = "system";
let homeFrameRetries = 0;

// Only the visible tab may be live. The embedded dashboard re-renders
// every 5 s, so switching to System unloads the Home iframe entirely;
// switching to Home pauses the System pollers (below) the same way.
function showTab(name) {
  activeTab = name;
  for (const b of document.querySelectorAll(".disp-tab")) {
    b.classList.toggle("active", b.dataset.tab === name);
  }
  $("tab-system").hidden = name !== "system";
  $("tab-home").hidden = name !== "home";
  const f = $("home-frame");
  if (name === "home") {
    if (!f.getAttribute("src")) f.setAttribute("src", TAB_HOME_SRC);
  } else if (f.getAttribute("src")) {
    f.removeAttribute("src");
  }
  try {
    localStorage.setItem("displayTab", name);
  } catch (e) {
    // Storage unavailable — tab still works, just isn't remembered.
  }
  history.replaceState(null, "", "#" + name);
}

for (const b of document.querySelectorAll(".disp-tab")) {
  b.addEventListener("click", () => showTab(b.dataset.tab));
}

// The Home iframe is same-origin: hide its own page header so only the
// device cards show under the tab bar. If the service was down when the
// tab opened, retry a few times so the kiosk recovers on its own.
$("home-frame").addEventListener("load", () => {
  const f = $("home-frame");
  if (!f.getAttribute("src")) return; // about:blank placeholder, not an error
  let doc = null;
  try {
    doc = f.contentDocument;
  } catch (e) {
    doc = null;
  }
  if (doc && doc.getElementById("devices")) {
    homeFrameRetries = 0;
    if (!doc.getElementById("kiosk-hide-header")) {
      const st = doc.createElement("style");
      st.id = "kiosk-hide-header";
      st.textContent = ".page-header { display: none !important; }";
      doc.head.appendChild(st);
    }
  } else if (homeFrameRetries++ < 5) {
    setTimeout(() => f.setAttribute("src", "/?retry=" + homeFrameRetries), 10000);
  }
});

// Initial tab: #home/#system hash wins (deep link, also used for testing),
// then the remembered tab, else System.
(function initTab() {
  const h = location.hash.slice(1);
  let name = "system";
  if (h === "home" || h === "system") {
    name = h;
  } else {
    try {
      if (localStorage.getItem("displayTab") === "home") name = "home";
    } catch (e) {
      // ignore
    }
  }
  showTab(name);
})();

refreshMetrics();
refreshLog();
tickClock();
setInterval(() => { if (activeTab === "system") refreshMetrics(); }, 2000);
setInterval(() => { if (activeTab === "system") refreshLog(); }, 3000);
setInterval(tickClock, 10000);