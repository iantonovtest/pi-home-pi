// TV device card.
import { togglePower, sendTvCommand, changeChannel, startEpgScan } from "../api.js";
import { effectiveValue, isApplying } from "../state.js";
import { applyingDots, powerIcon } from "../icons.js";
import { formatProgramTime } from "../utils.js";
import { openEpgModal } from "../epgModal.js";

export function tvCard(device) {
  const card = document.createElement("div");
  card.className = "device-card tv";

  const header = document.createElement("div");
  header.className = "advanced-header";

  const name = document.createElement("span");
  name.className = "device-name";
  name.textContent = device.name;

  const label = document.createElement("label");
  label.className = "switch";
  const input = document.createElement("input");
  input.type = "checkbox";
  input.checked = effectiveValue(device, "on");
  input.addEventListener("change", () => togglePower(device.id, input.checked));
  const slider = document.createElement("span");
  slider.className = "slider";
  label.appendChild(input);
  label.appendChild(slider);

  header.appendChild(name);
  if (isApplying(device.id)) header.appendChild(applyingDots());
  header.appendChild(powerIcon(effectiveValue(device, "on")));
  header.appendChild(label);
  card.appendChild(header);

  if (!effectiveValue(device, "on")) {
    const offNote = document.createElement("div");
    offNote.className = "sensors";
    offNote.textContent = "TV is off";
    card.appendChild(offNote);
    return card;
  }

  if (device.sourceTitle) {
    const source = document.createElement("div");
    source.className = "sensors";
    let text = `Now: ${device.sourceTitle}`;
    if (device.programTitle) {
      text += ` — ${device.programTitle}`;
      const timeRange = formatProgramTime(device.programStart, device.programDurationSec);
      if (timeRange) text += ` (${timeRange})`;
    }
    source.textContent = text;
    card.appendChild(source);
  }

  // Channel switcher, populated from the TV's own channel lineup
  if (device.channels && device.channels.length > 0) {
    const channelRow = document.createElement("div");
    channelRow.className = "controls-row";

    const channelLabel = document.createElement("span");
    channelLabel.className = "control-label";
    channelLabel.textContent = "Channel";

    const channelSelect = document.createElement("select");
    const placeholder = document.createElement("option");
    placeholder.textContent = "Change channel...";
    placeholder.value = "";
    channelSelect.appendChild(placeholder);
    const effectiveSource = effectiveValue(device, "sourceUri");
    device.channels.forEach((ch) => {
      const opt = document.createElement("option");
      opt.value = ch.uri;
      opt.textContent = ch.dispNum ? `${ch.dispNum} ${ch.title}` : ch.title;
      if (ch.uri === effectiveSource) opt.selected = true;
      channelSelect.appendChild(opt);
    });
    channelSelect.addEventListener("change", () => {
      if (channelSelect.value) changeChannel(device.id, channelSelect.value);
    });

    channelRow.appendChild(channelLabel);
    channelRow.appendChild(channelSelect);
    card.appendChild(channelRow);
  }

  // Volume row
  const volRow = document.createElement("div");
  volRow.className = "controls-row";

  const volDown = document.createElement("button");
  volDown.className = "temp-btn";
  volDown.textContent = "-";
  volDown.addEventListener("click", () => sendTvCommand(device.id, "VolumeDown"));

  const volLabel = document.createElement("span");
  volLabel.className = "control-label";
  volLabel.textContent = device.muted ? "Muted" : device.volume !== null && device.volume !== undefined ? `Vol ${device.volume}` : "Volume";

  const muteBtn = document.createElement("button");
  muteBtn.className = "speed-btn";
  muteBtn.textContent = "Mute";
  muteBtn.addEventListener("click", () => sendTvCommand(device.id, "Mute"));

  const volUp = document.createElement("button");
  volUp.className = "temp-btn";
  volUp.textContent = "+";
  volUp.addEventListener("click", () => sendTvCommand(device.id, "VolumeUp"));

  volRow.appendChild(volDown);
  volRow.appendChild(volLabel);
  volRow.appendChild(muteBtn);
  volRow.appendChild(volUp);
  card.appendChild(volRow);

  // D-pad
  const dpad = document.createElement("div");
  dpad.className = "dpad";

  const dpadButton = (label, command, gridArea) => {
    const btn = document.createElement("button");
    btn.className = "dpad-btn";
    btn.style.gridArea = gridArea;
    btn.textContent = label;
    btn.addEventListener("click", () => sendTvCommand(device.id, command));
    return btn;
  };

  dpad.appendChild(dpadButton("▲", "Up", "up"));
  dpad.appendChild(dpadButton("◀", "Left", "left"));
  dpad.appendChild(dpadButton("OK", "Confirm", "center"));
  dpad.appendChild(dpadButton("▶", "Right", "right"));
  dpad.appendChild(dpadButton("▼", "Down", "down"));
  card.appendChild(dpad);

  // Home / Back / Exit row
  const navRow = document.createElement("div");
  navRow.className = "controls-row";
  [
    ["Home", "Home"],
    ["Back", "Return"],
    ["Exit", "Exit"],
  ].forEach(([navLabel, command]) => {
    const btn = document.createElement("button");
    btn.className = "speed-btn";
    btn.textContent = navLabel;
    btn.addEventListener("click", () => sendTvCommand(device.id, command));
    navRow.appendChild(btn);
  });
  card.appendChild(navRow);

  // All-commands dropdown, populated from the TV's own reported command list
  if (device.availableCommands && device.availableCommands.length > 0) {
    const cmdRow = document.createElement("div");
    cmdRow.className = "controls-row";

    const cmdLabel = document.createElement("span");
    cmdLabel.className = "control-label";
    cmdLabel.textContent = "More";

    const cmdSelect = document.createElement("select");
    const placeholder = document.createElement("option");
    placeholder.textContent = "Select command...";
    placeholder.value = "";
    cmdSelect.appendChild(placeholder);
    device.availableCommands.forEach((cmd) => {
      const opt = document.createElement("option");
      opt.value = cmd;
      opt.textContent = cmd;
      cmdSelect.appendChild(opt);
    });
    cmdSelect.addEventListener("change", () => {
      if (cmdSelect.value) sendTvCommand(device.id, cmdSelect.value);
    });

    cmdRow.appendChild(cmdLabel);
    cmdRow.appendChild(cmdSelect);
    card.appendChild(cmdRow);
  }

  // EPG snapshot button hidden by default: scanning the full channel lineup
  // takes several minutes and visibly disrupts the TV. Backend support
  // (start/poll/cancel) is still in place; flip this to true to show it again.
  const SHOW_EPG_SCAN_BUTTON = false;
  if (SHOW_EPG_SCAN_BUTTON && device.channels && device.channels.length > 0) {
    const epgBtn = document.createElement("button");
    epgBtn.className = "speed-btn";
    epgBtn.textContent = `Scan EPG (${device.channels.length} channels, disrupts TV)`;
    epgBtn.addEventListener("click", async () => {
      await startEpgScan(device.id);
      openEpgModal(device.id, device.name);
    });
    card.appendChild(epgBtn);
  }

  return card;
}
