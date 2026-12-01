// Denon AVR receiver card (CEOL): power, input, master volume, mute and
// HEOS play/pause on the NET input. The device has two layers: HEOS (playback
// when NET is selected) and the Denon AVR telnet protocol (power, input,
// master volume, mute). All changes apply optimistically and settle on the
// next poll; input buttons are rendered from the driver's availableCommands
// (Input:* entries).
import { togglePower, applyCommandOptimistic } from "../api.js";
import { effectiveValue, isApplying } from "../state.js";
import { applyingDots, soundIcon, playIcon, pauseIcon, stopIcon, nextIcon, prevIcon } from "../icons.js";

const VOLUME_STEP = 1;

function setVolume(id, level) {
  const clamped = Math.max(0, Math.min(98, level));
  applyCommandOptimistic(id, { avVolume: clamped }, `Volume:${clamped}`);
}

export function heosCard(device) {
  const card = document.createElement("div");
  card.className = "device-card heos";

  const on = effectiveValue(device, "on"); // HEOS play state (NET input)
  const power = effectiveValue(device, "power"); // real AVR power (telnet)
  const muted = !!effectiveValue(device, "mute");
  const currentInput = effectiveValue(device, "input") || "?";
  const rawVolume = effectiveValue(device, "avVolume");
  const volume = rawVolume == null ? null : rawVolume; // null = unknown

  const header = document.createElement("div");
  header.className = "advanced-header";

  const name = document.createElement("span");
  name.className = "device-name";
  name.appendChild(document.createTextNode(device.name + " "));
  name.appendChild(soundIcon(!!on)); // waves pulse while playing

  const switchLabel = document.createElement("label");
  switchLabel.className = "switch";
  const powerBox = document.createElement("input");
  powerBox.type = "checkbox";
  powerBox.checked = !!power;
  powerBox.addEventListener("change", () =>
    applyCommandOptimistic(
      device.id,
      { power: powerBox.checked },
      powerBox.checked ? "PowerOn" : "PowerOff"
    )
  );
  const slider = document.createElement("span");
  slider.className = "slider";
  switchLabel.appendChild(powerBox);
  switchLabel.appendChild(slider);

  header.appendChild(name);
  if (isApplying(device.id)) header.appendChild(applyingDots());
  header.appendChild(switchLabel);
  card.appendChild(header);

  if (!power) {
    const offNote = document.createElement("div");
    offNote.className = "sensors";
    offNote.textContent = "Standby";
    card.appendChild(offNote);
    return card;
  }

  // Input status row
  const status = document.createElement("div");
  status.className = "sensors";
  status.textContent = `Input: ${currentInput}` + (muted ? " (muted)" : "");
  card.appendChild(status);

  // Volume row: - / level / +  (AVR master volume, absolute 0-98)
  const volRow = document.createElement("div");
  volRow.className = "controls-row";

  const volDown = document.createElement("button");
  volDown.className = "temp-btn";
  volDown.textContent = "-";
  volDown.disabled = volume == null;
  volDown.addEventListener("click", () => setVolume(device.id, volume - VOLUME_STEP));

  const volLabel = document.createElement("span");
  volLabel.className = "control-label";
  volLabel.textContent = volume == null ? "Vol —" : `Vol ${volume}`;

  const volUp = document.createElement("button");
  volUp.className = "temp-btn";
  volUp.textContent = "+";
  volUp.disabled = volume == null;
  volUp.addEventListener("click", () => setVolume(device.id, volume + VOLUME_STEP));

  volRow.appendChild(volDown);
  volRow.appendChild(volLabel);
  volRow.appendChild(volUp);
  card.appendChild(volRow);

  // Controls row: mute, plus play/pause while the NET input is selected
  const ctrlRow = document.createElement("div");
  ctrlRow.className = "controls-row";

  const muteBtn = document.createElement("button");
  muteBtn.className = "speed-btn";
  muteBtn.textContent = muted ? "Unmute" : "Mute";
  muteBtn.addEventListener("click", () =>
    applyCommandOptimistic(device.id, { mute: !muted }, muted ? "Unmute" : "Mute")
  );
  ctrlRow.appendChild(muteBtn);

  if (currentInput === "NET") {
    const playBtn = document.createElement("button");
    playBtn.className = "speed-btn";
    playBtn.textContent = on ? "Pause" : "Play";
    playBtn.addEventListener("click", () => togglePower(device.id, !on));
    ctrlRow.appendChild(playBtn);
  }

  card.appendChild(ctrlRow);

  // CD transport row: Prev / Play / Pause / Next / Stop, driven via
  // the HEOS player API (set_play_state / play_next / play_previous).
  // This firmware exposes no transport state or track-progress field
  // to settle against, so no optimistic patch - the three dots in
  // the header still track the in-flight request.
  if (currentInput === "CD") {
    const trRow = document.createElement("div");
    trRow.className = "controls-row";
    const trIcons = {
      CDPrev: prevIcon,
      CDPlay: playIcon,
      CDPause: pauseIcon,
      CDNext: nextIcon,
      CDStop: stopIcon,
    };
    [
      ["CDPrev", "Prev"],
      ["CDPlay", "Play"],
      ["CDPause", "Pause"],
      ["CDNext", "Next"],
      ["CDStop", "Stop"],
    ].forEach(([cmd, label]) => {
      const btn = document.createElement("button");
      btn.className = "temp-btn icon-btn";
      btn.appendChild(trIcons[cmd]());
      btn.title = "CD " + label;
      btn.setAttribute("aria-label", "CD " + label);
      btn.addEventListener("click", () =>
        applyCommandOptimistic(device.id, {}, cmd)
      );
      trRow.appendChild(btn);
    });
    card.appendChild(trRow);
  }

  // Input grid, built from the driver's Input:* commands
  const inputs = (device.availableCommands || [])
    .filter((c) => c.startsWith("Input:"))
    .map((c) => c.slice(6));
  if (inputs.length) {
    const grid = document.createElement("div");
    grid.className = "input-grid";
    inputs.forEach((source) => {
      const btn = document.createElement("button");
      btn.className = "input-btn" + (source === currentInput ? " active" : "");
      btn.textContent = source;
      btn.addEventListener("click", () =>
        applyCommandOptimistic(device.id, { input: source }, `Input:${source}`)
      );
      grid.appendChild(btn);
    });
    card.appendChild(grid);
  }

  return card;
}
