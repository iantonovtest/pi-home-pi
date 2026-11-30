// Vacuum map modal: QR login flow, live map image, and zone-clean drawing.
import { makeModal } from "./modal.js";
import { setVacuum } from "./api.js";
import { render } from "./render.js";

export async function openMapLoginModal(deviceId, deviceName) {
  const { overlay, box } = makeModal(`Connect map — ${deviceName}`);

  const info = document.createElement("div");
  info.className = "epg-status";
  info.textContent = "Requesting QR code...";
  box.appendChild(info);

  const imgWrap = document.createElement("div");
  imgWrap.style.textAlign = "center";
  box.appendChild(imgWrap);

  const res = await fetch(`/api/devices/${deviceId}/map/login/start`, { method: "POST" });
  if (!res.ok) {
    info.textContent = "Failed to get QR code. Try again.";
    return;
  }
  const data = await res.json();
  const img = document.createElement("img");
  img.src = data.qr;
  img.style.maxWidth = "260px";
  img.style.background = "#fff";
  img.style.padding = "8px";
  img.style.borderRadius = "8px";
  imgWrap.appendChild(img);
  info.textContent = "Scan this QR code with the Mi Home app (Profile > scan icon), then approve.";

  const poll = setInterval(async () => {
    const pr = await fetch(`/api/devices/${deviceId}/map/login/poll`, { method: "POST" });
    const pd = await pr.json();
    if (pd.loggedIn) {
      clearInterval(poll);
      info.textContent = "Connected! Loading map...";
      overlay.remove();
      openMapModal(deviceId, deviceName);
      render();
    } else if (pd.error) {
      info.textContent = "Login error / expired. Close and retry.";
      clearInterval(poll);
    }
  }, 2000);
  overlay._cleanup = () => clearInterval(poll);
}

export function openMapModal(deviceId, deviceName) {
  const { overlay, box } = makeModal(`Map — ${deviceName}`);

  const info = document.createElement("div");
  info.className = "epg-status";
  info.textContent = "Loading map...";
  box.appendChild(info);

  // Zone-drawing container: the image plus an absolutely-positioned canvas
  // overlay to draw the selection rectangle on.
  const container = document.createElement("div");
  container.style.position = "relative";
  container.style.display = "inline-block";
  container.style.lineHeight = "0";
  box.appendChild(container);

  const img = document.createElement("img");
  img.style.maxWidth = "100%";
  img.style.borderRadius = "8px";
  img.style.imageRendering = "pixelated";
  container.appendChild(img);

  const canvas = document.createElement("canvas");
  canvas.style.position = "absolute";
  canvas.style.left = "0";
  canvas.style.top = "0";
  canvas.style.cursor = "crosshair";
  container.appendChild(canvas);

  let calibration = null;
  let drawMode = false;
  let dragStart = null;
  let dragRect = null;

  const controls = document.createElement("div");
  controls.className = "controls-row";
  const drawBtn = document.createElement("button");
  drawBtn.className = "speed-btn";
  drawBtn.textContent = "Draw zone";
  const cleanZoneBtn = document.createElement("button");
  cleanZoneBtn.className = "speed-btn";
  cleanZoneBtn.textContent = "Clean drawn zone";
  cleanZoneBtn.disabled = true;
  controls.appendChild(drawBtn);
  controls.appendChild(cleanZoneBtn);
  box.appendChild(controls);

  const hint = document.createElement("div");
  hint.className = "sensors";
  box.appendChild(hint);

  const syncCanvas = () => {
    canvas.width = img.clientWidth;
    canvas.height = img.clientHeight;
    canvas.style.width = img.clientWidth + "px";
    canvas.style.height = img.clientHeight + "px";
  };

  const drawRect = () => {
    const ctx = canvas.getContext("2d");
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    if (dragRect) {
      ctx.strokeStyle = "#4caf50";
      ctx.lineWidth = 2;
      ctx.fillStyle = "rgba(76,175,80,0.25)";
      ctx.fillRect(dragRect.x, dragRect.y, dragRect.w, dragRect.h);
      ctx.strokeRect(dragRect.x, dragRect.y, dragRect.w, dragRect.h);
    }
  };

  // Convert a click position (in displayed-image pixels) to vacuum coords
  // using the 3 calibration points (an affine map, but axis-aligned here).
  const displayToVacuum = (dispX, dispY) => {
    if (!calibration || calibration.length < 3) return null;
    // Displayed image is scaled from the natural PNG size.
    const scaleX = img.naturalWidth / img.clientWidth;
    const scaleY = img.naturalHeight / img.clientHeight;
    const px = dispX * scaleX;
    const py = dispY * scaleY;
    const p0 = calibration[0]; // origin
    const p1 = calibration[1]; // +x in vacuum
    const p2 = calibration[2]; // +y in vacuum
    const dxMap = p1.map.x - p0.map.x;
    const dxVac = p1.vacuum.x - p0.vacuum.x;
    const dyMap = p2.map.y - p0.map.y;
    const dyVac = p2.vacuum.y - p0.vacuum.y;
    if (dxMap === 0 || dyMap === 0) return null;
    const vx = p0.vacuum.x + (px - p0.map.x) * (dxVac / dxMap);
    const vy = p0.vacuum.y + (py - p0.map.y) * (dyVac / dyMap);
    return { x: Math.round(vx), y: Math.round(vy) };
  };

  drawBtn.addEventListener("click", async () => {
    if (!drawMode) {
      // fetch calibration lazily
      const cr = await fetch(`/api/devices/${deviceId}/map/calibration`);
      if (cr.ok) {
        calibration = (await cr.json()).calibration;
        drawMode = true;
        drawBtn.classList.add("active");
        hint.textContent = "Drag on the map to draw a rectangle, then Clean drawn zone.";
      } else {
        hint.textContent = "Zone drawing needs a saved map (run a full clean once).";
      }
    } else {
      drawMode = false;
      drawBtn.classList.remove("active");
      dragRect = null;
      cleanZoneBtn.disabled = true;
      drawRect();
      hint.textContent = "";
    }
  });

  const getPos = (e) => {
    const rect = canvas.getBoundingClientRect();
    const t = e.touches ? e.touches[0] : e;
    return { x: t.clientX - rect.left, y: t.clientY - rect.top };
  };

  canvas.addEventListener("mousedown", (e) => {
    if (!drawMode) return;
    dragStart = getPos(e);
    dragRect = { x: dragStart.x, y: dragStart.y, w: 0, h: 0 };
  });
  canvas.addEventListener("mousemove", (e) => {
    if (!drawMode || !dragStart) return;
    const p = getPos(e);
    dragRect = {
      x: Math.min(dragStart.x, p.x),
      y: Math.min(dragStart.y, p.y),
      w: Math.abs(p.x - dragStart.x),
      h: Math.abs(p.y - dragStart.y),
    };
    drawRect();
  });
  window.addEventListener("mouseup", () => {
    if (dragStart && dragRect && dragRect.w > 4 && dragRect.h > 4) {
      cleanZoneBtn.disabled = false;
    }
    dragStart = null;
  });

  cleanZoneBtn.addEventListener("click", () => {
    if (!dragRect || !calibration) return;
    const a = displayToVacuum(dragRect.x, dragRect.y);
    const b = displayToVacuum(dragRect.x + dragRect.w, dragRect.y + dragRect.h);
    if (!a || !b) {
      hint.textContent = "Could not compute zone coordinates.";
      return;
    }
    const x1 = Math.min(a.x, b.x);
    const y1 = Math.min(a.y, b.y);
    const x2 = Math.max(a.x, b.x);
    const y2 = Math.max(a.y, b.y);
    // Roborock zoned_clean: [[x1, y1, x2, y2, iterations], ...]
    setVacuum(deviceId, { zones: [[x1, y1, x2, y2, 1]] });
    hint.textContent = "Sent zone clean command.";
    dragRect = null;
    cleanZoneBtn.disabled = true;
    drawRect();
  });

  const reload = () => {
    const url = `/api/devices/${deviceId}/map.png?t=${Date.now()}`;
    fetch(url).then((r) => {
      if (!r.ok) {
        info.textContent = "Map not available yet (vacuum may need to run once, or session expired).";
        return;
      }
      return r.blob().then((b) => {
        img.onload = syncCanvas;
        img.src = URL.createObjectURL(b);
        info.textContent = "Live map (updates every 10s while open)";
      });
    });
  };
  reload();
  const interval = setInterval(reload, 10000);
  overlay._cleanup = () => clearInterval(interval);
}
