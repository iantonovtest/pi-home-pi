// EPG (electronic program guide) full-channel-lineup scan modal.
import { startEpgScan, fetchEpgState, cancelEpgScan } from "./api.js";
import { formatProgramTime } from "./utils.js";

export function openEpgModal(deviceId, deviceName) {
  const existing = document.getElementById("epg-modal");
  if (existing) existing.remove();

  const overlay = document.createElement("div");
  overlay.id = "epg-modal";
  overlay.className = "epg-overlay";

  const box = document.createElement("div");
  box.className = "epg-box";

  const header = document.createElement("div");
  header.className = "epg-header";

  const title = document.createElement("h2");
  title.textContent = `EPG snapshot — ${deviceName}`;

  const closeBtn = document.createElement("button");
  closeBtn.className = "speed-btn";
  closeBtn.textContent = "Close";
  closeBtn.addEventListener("click", () => {
    clearInterval(pollHandle);
    overlay.remove();
  });

  header.appendChild(title);
  header.appendChild(closeBtn);
  box.appendChild(header);

  const status = document.createElement("div");
  status.className = "epg-status";
  box.appendChild(status);

  const cancelBtn = document.createElement("button");
  cancelBtn.className = "speed-btn";
  cancelBtn.textContent = "Cancel scan";
  cancelBtn.addEventListener("click", () => cancelEpgScan(deviceId));
  box.appendChild(cancelBtn);

  const table = document.createElement("div");
  table.className = "epg-table";
  box.appendChild(table);

  overlay.appendChild(box);
  document.body.appendChild(overlay);

  const renderState = (state) => {
    status.textContent = state.running
      ? `Scanning channel ${state.done}/${state.total}... (TV will keep changing channels until this finishes)`
      : `Done — ${state.results.length} channels scanned. Original channel restored.`;
    cancelBtn.style.display = state.running ? "inline-block" : "none";

    table.innerHTML = "";
    state.results.forEach((r) => {
      const row = document.createElement("div");
      row.className = "details-row";

      const key = document.createElement("span");
      key.className = "details-key";
      key.textContent = r.dispNum ? `${r.dispNum} ${r.title}` : r.title;

      const val = document.createElement("span");
      val.className = "details-value";
      const timeRange = formatProgramTime(r.startDateTime, r.durationSec);
      val.textContent = r.programTitle ? `${r.programTitle}${timeRange ? " (" + timeRange + ")" : ""}` : "--";

      row.appendChild(key);
      row.appendChild(val);
      table.appendChild(row);
    });
  };

  const poll = async () => {
    const state = await fetchEpgState(deviceId);
    renderState(state);
    if (!state.running) clearInterval(pollHandle);
  };

  const pollHandle = setInterval(poll, 1500);
  poll();
}
