// Network scan modal + device relocation ("find this device's new IP").
import { makeModal } from "./modal.js";
import { render } from "./render.js";

export async function openNetworkScanModal(force) {
  const { box } = makeModal("Network Scan");

  const info = document.createElement("div");
  info.className = "epg-status";
  info.textContent = "Scanning local network...";
  box.appendChild(info);

  const rescanBtn = document.createElement("button");
  rescanBtn.className = "speed-btn";
  rescanBtn.textContent = "Rescan";
  rescanBtn.addEventListener("click", () => openNetworkScanModal(true));
  box.appendChild(rescanBtn);

  const table = document.createElement("div");
  table.className = "network-table";
  box.appendChild(table);

  try {
    const res = await fetch(`/api/network/scan?force=${force ? "true" : "false"}`);
    const data = await res.json();
    const hosts = data.hosts || [];
    info.textContent = `${hosts.length} host${hosts.length === 1 ? "" : "s"} found`;
    table.innerHTML = "";
    hosts.forEach((h) => {
      const row = document.createElement("div");
      row.className = h.knownDevice ? "network-row known" : "network-row";

      const ip = document.createElement("span");
      ip.className = "net-ip";
      ip.textContent = h.ip;

      const mac = document.createElement("span");
      mac.className = "net-mac";
      mac.textContent = h.mac;

      const name = document.createElement("span");
      name.className = "net-name";
      name.textContent = h.knownDevice ? `${h.knownDevice.name} (known device)` : "";

      row.appendChild(ip);
      row.appendChild(mac);
      row.appendChild(name);
      table.appendChild(row);
    });
  } catch (e) {
    info.textContent = "Scan failed.";
  }
}

export async function relocateDevice(deviceId, buttonEl) {
  buttonEl.disabled = true;
  buttonEl.textContent = "Searching...";
  try {
    const res = await fetch(`/api/devices/${deviceId}/relocate`, { method: "POST" });
    const data = await res.json();
    if (!data.found) {
      buttonEl.textContent = "Not found";
    } else {
      buttonEl.textContent = data.changed ? `Moved to ${data.ip}` : `Already at ${data.ip}`;
    }
  } catch (e) {
    buttonEl.textContent = "Error";
  }
  render();
}

export function relocateButton(device) {
  if (!device.mac) return null;
  const btn = document.createElement("button");
  btn.className = "speed-btn";
  btn.textContent = "Relocate";
  btn.addEventListener("click", () => relocateDevice(device.id, btn));
  return btn;
}
