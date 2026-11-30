// Generic modal scaffolding shared by network scan / map / EPG modals.
import { render } from "./render.js";

export function closeAnyModal() {
  const m = document.getElementById("modal-overlay");
  if (m) m.remove();
}

export function makeModal(title) {
  closeAnyModal();
  const overlay = document.createElement("div");
  overlay.id = "modal-overlay";
  overlay.className = "epg-overlay";
  const box = document.createElement("div");
  box.className = "epg-box";
  const header = document.createElement("div");
  header.className = "epg-header";
  const h = document.createElement("h2");
  h.textContent = title;
  const closeBtn = document.createElement("button");
  closeBtn.className = "speed-btn";
  closeBtn.textContent = "Close";
  closeBtn.addEventListener("click", () => {
    if (overlay._cleanup) overlay._cleanup();
    overlay.remove();
    render();
  });
  header.appendChild(h);
  header.appendChild(closeBtn);
  box.appendChild(header);
  overlay.appendChild(box);
  document.body.appendChild(overlay);
  return { overlay, box };
}
