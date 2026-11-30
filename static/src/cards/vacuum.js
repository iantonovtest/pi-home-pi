// Vacuum device card: actions, fan speed, room cleaning, map integration.
import { setVacuum } from "../api.js";
import { expandedDetails, effectiveValue, isApplying } from "../state.js";
import { applyingDots, fanIcon } from "../icons.js";
import { formatDuration } from "../utils.js";
import { relocateButton } from "../networkScan.js";
import { openMapModal, openMapLoginModal } from "../mapModal.js";

const VACUUM_ACTIONS = [
  { label: "Start", action: "start" },
  { label: "Pause", action: "pause" },
  { label: "Stop", action: "stop" },
  { label: "Dock", action: "home" },
  { label: "Spot", action: "spot" },
  { label: "Find", action: "find" },
];

export function vacuumCard(device) {
  const card = document.createElement("div");
  card.className = "device-card advanced";

  const header = document.createElement("div");
  header.className = "advanced-header";

  const name = document.createElement("span");
  name.className = "device-name";
  name.textContent = device.name;

  const stateBadge = document.createElement("span");
  const isCleaning = device.state === "Cleaning" || device.inZoneCleaning || device.inSegmentCleaning;
  const isError = device.errorCode && device.errorCode !== 0;
  stateBadge.className = `mode-badge ${isError ? "manual" : isCleaning ? "auto" : ""}`;
  if (!isError && !isCleaning) stateBadge.style.background = "#3a3a3a";
  stateBadge.textContent = device.state ? device.state.toUpperCase() : "UNKNOWN";

  header.appendChild(name);
  header.appendChild(stateBadge);
  if (isApplying(device.id)) header.appendChild(applyingDots());
  if (isCleaning) header.appendChild(fanIcon(true));
  card.appendChild(header);

  if (device.online === false) {
    const offlineNote = document.createElement("div");
    offlineNote.className = "off-cycle-note";
    offlineNote.textContent = "Unreachable — showing last known status";
    card.appendChild(offlineNote);
    const relocBtn = relocateButton(device);
    if (relocBtn) card.appendChild(relocBtn);
  }

  // Sensor readouts
  const sensors = document.createElement("div");
  sensors.className = "sensors";
  const readouts = [`Battery ${device.battery ?? "--"}%`];
  if (device.cleanAreaM2 !== undefined && device.cleanAreaM2 !== null) {
    readouts.push(`${device.cleanAreaM2} m\u00b2 this session`);
  }
  if (device.cleanTimeSec !== undefined && device.cleanTimeSec !== null) {
    readouts.push(formatDuration(device.cleanTimeSec));
  }
  sensors.textContent = readouts.join("  •  ");
  card.appendChild(sensors);

  if (isError) {
    const errNote = document.createElement("div");
    errNote.className = "off-cycle-note";
    errNote.textContent = `Error: ${device.error ?? device.errorCode}`;
    card.appendChild(errNote);
  }

  // Consumable warnings (only show ones that are low)
  const lowConsumables = [
    ["Main brush", device.mainBrushLeftPct],
    ["Side brush", device.sideBrushLeftPct],
    ["Filter", device.filterLeftPct],
    ["Sensor", device.sensorLeftPct],
  ].filter(([, pct]) => pct !== undefined && pct !== null && pct <= 10);
  if (lowConsumables.length > 0) {
    const warnNote = document.createElement("div");
    warnNote.className = "off-cycle-note";
    warnNote.textContent = `Replace soon: ${lowConsumables.map(([n, p]) => `${n} (${p}%)`).join(", ")}`;
    card.appendChild(warnNote);
  }

  // Action buttons
  const actionRow = document.createElement("div");
  actionRow.className = "mode-row wrap";
  VACUUM_ACTIONS.forEach(({ label: actionLabel, action }) => {
    const btn = document.createElement("button");
    btn.className = "mode-btn";
    btn.textContent = actionLabel;
    btn.addEventListener("click", () => setVacuum(device.id, { action }));
    actionRow.appendChild(btn);
  });
  card.appendChild(actionRow);

  // Fan speed selector
  if (device.fanSpeedPresets && device.fanSpeedPresets.length > 0) {
    const fanRow = document.createElement("div");
    fanRow.className = "controls-row";

    const fanLabel = document.createElement("span");
    fanLabel.className = "control-label";
    fanLabel.textContent = "Suction";

    const fanSelect = document.createElement("select");
    const effectivePreset = effectiveValue(device, "fanSpeedPreset");
    device.fanSpeedPresets.forEach((preset) => {
      const opt = document.createElement("option");
      opt.value = preset;
      opt.textContent = preset;
      if (preset === effectivePreset) opt.selected = true;
      fanSelect.appendChild(opt);
    });
    fanSelect.addEventListener("change", () => setVacuum(device.id, { fanSpeed: fanSelect.value }));

    fanRow.appendChild(fanLabel);
    fanRow.appendChild(fanSelect);
    card.appendChild(fanRow);
  }

  // Room cleaning: pick one or more rooms, then start. Rooms come from the
  // vacuum's saved map (may be empty until the vacuum has an active map).
  if (device.rooms && device.rooms.length > 0) {
    const roomLabel = document.createElement("div");
    roomLabel.className = "control-label";
    roomLabel.textContent = "Clean rooms";
    card.appendChild(roomLabel);

    const roomRow = document.createElement("div");
    roomRow.className = "mode-row wrap";
    const selectedRooms = new Set();
    device.rooms.forEach((room) => {
      const btn = document.createElement("button");
      btn.className = "mode-btn";
      btn.textContent = room.name;
      btn.addEventListener("click", () => {
        if (selectedRooms.has(room.id)) {
          selectedRooms.delete(room.id);
          btn.classList.remove("active");
        } else {
          selectedRooms.add(room.id);
          btn.classList.add("active");
        }
      });
      roomRow.appendChild(btn);
    });
    card.appendChild(roomRow);

    const startRoomsBtn = document.createElement("button");
    startRoomsBtn.className = "speed-btn";
    startRoomsBtn.textContent = "Clean selected rooms";
    startRoomsBtn.addEventListener("click", () => {
      if (selectedRooms.size === 0) return;
      setVacuum(device.id, { rooms: Array.from(selectedRooms) });
    });
    card.appendChild(startRoomsBtn);
  } else {
    const noRooms = document.createElement("div");
    noRooms.className = "sensors";
    noRooms.textContent = "Room cleaning: no rooms mapped yet (run a full clean once to build the map).";
    card.appendChild(noRooms);
  }

  // Child lock toggle
  const lockRow = document.createElement("div");
  lockRow.className = "controls-row";
  const lockBtn = document.createElement("button");
  lockBtn.className = "speed-btn";
  const childLock = effectiveValue(device, "childLock");
  lockBtn.textContent = `Child lock: ${childLock ? "On" : "Off"}`;
  lockBtn.addEventListener("click", () => setVacuum(device.id, { childLock: !childLock }));
  lockRow.appendChild(lockBtn);
  card.appendChild(lockRow);

  // Map section (Xiaomi cloud)
  if (device.mapSupported) {
    const mapRow = document.createElement("div");
    mapRow.className = "controls-row";
    if (device.mapLoggedIn) {
      const mapBtn = document.createElement("button");
      mapBtn.className = "speed-btn";
      mapBtn.textContent = "Show Map";
      mapBtn.addEventListener("click", () => openMapModal(device.id, device.name));
      mapRow.appendChild(mapBtn);
    } else {
      const loginBtn = document.createElement("button");
      loginBtn.className = "speed-btn";
      loginBtn.textContent = "Connect map (scan QR)";
      loginBtn.addEventListener("click", () => openMapLoginModal(device.id, device.name));
      mapRow.appendChild(loginBtn);
    }
    card.appendChild(mapRow);
  }

  // Collapsible details: consumables (full %), lifetime totals
  const detailsToggle = document.createElement("button");
  detailsToggle.className = "details-toggle";

  const details = document.createElement("div");
  details.className = "details-panel";
  const isExpanded = expandedDetails.has(device.id);
  details.classList.toggle("hidden", !isExpanded);
  detailsToggle.textContent = isExpanded ? "Details ▴" : "Details ▾";

  const rows = [
    ["Main brush life", device.mainBrushLeftPct !== undefined && device.mainBrushLeftPct !== null ? `${device.mainBrushLeftPct}%` : "--"],
    ["Side brush life", device.sideBrushLeftPct !== undefined && device.sideBrushLeftPct !== null ? `${device.sideBrushLeftPct}%` : "--"],
    ["Filter life", device.filterLeftPct !== undefined && device.filterLeftPct !== null ? `${device.filterLeftPct}%` : "--"],
    ["Sensor life", device.sensorLeftPct !== undefined && device.sensorLeftPct !== null ? `${device.sensorLeftPct}%` : "--"],
    ["Total cleans", device.totalCleanCount ?? "--"],
    ["Total area cleaned", device.totalCleanAreaM2 !== undefined && device.totalCleanAreaM2 !== null ? `${device.totalCleanAreaM2} m\u00b2` : "--"],
    ["Total clean time", formatDuration(device.totalCleanDurationSec)],
  ];

  rows.forEach(([rowLabel, value]) => {
    const row = document.createElement("div");
    row.className = "details-row";

    const key = document.createElement("span");
    key.className = "details-key";
    key.textContent = rowLabel;

    const val = document.createElement("span");
    val.className = "details-value";
    val.textContent = value;

    row.appendChild(key);
    row.appendChild(val);
    details.appendChild(row);
  });

  detailsToggle.addEventListener("click", () => {
    const hidden = details.classList.toggle("hidden");
    detailsToggle.textContent = hidden ? "Details ▾" : "Details ▴";
    if (hidden) {
      expandedDetails.delete(device.id);
    } else {
      expandedDetails.add(device.id);
    }
  });

  card.appendChild(detailsToggle);
  card.appendChild(details);

  return card;
}
