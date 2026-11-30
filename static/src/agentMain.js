// Standalone chat UI for the home agent (/agent page). Not part of the
// device-card system in src/cards/ - this is its own small self-contained
// module since it isn't a dashboard device card.

const root = document.getElementById("agent-root");

// ---------- Toolbar: thinking-mode switch + debug panel toggle ----------

const toolbar = document.createElement("div");
toolbar.className = "agent-toolbar";

const thinkLabel = document.createElement("label");
thinkLabel.className = "switch small agent-think-switch";
const thinkInput = document.createElement("input");
thinkInput.type = "checkbox";
thinkInput.title = "Ask the model to reason step-by-step before answering (only has an effect on models with a thinking mode, e.g. qwen3).";
const thinkSlider = document.createElement("span");
thinkSlider.className = "slider";
thinkLabel.appendChild(thinkInput);
thinkLabel.appendChild(thinkSlider);

const thinkText = document.createElement("span");
thinkText.className = "control-label";
thinkText.textContent = "Thinking mode";

const debugToggleBtn = document.createElement("button");
debugToggleBtn.type = "button";
debugToggleBtn.className = "speed-btn agent-debug-btn";
debugToggleBtn.textContent = "Debug: off";

toolbar.appendChild(thinkLabel);
toolbar.appendChild(thinkText);
toolbar.appendChild(debugToggleBtn);
root.appendChild(toolbar);

// ---------- Debug panel: full raw request/response log ----------

const debugPanel = document.createElement("div");
debugPanel.className = "agent-debug-panel hidden";
root.appendChild(debugPanel);

let debugVisible = false;
debugToggleBtn.addEventListener("click", () => {
  debugVisible = !debugVisible;
  debugPanel.classList.toggle("hidden", !debugVisible);
  debugToggleBtn.textContent = `Debug: ${debugVisible ? "on" : "off"}`;
});

function logDebugEntry(userText, data) {
  const entry = document.createElement("div");
  entry.className = "agent-debug-entry";

  const header = document.createElement("div");
  header.className = "agent-debug-entry-header";
  header.textContent = `${new Date().toLocaleTimeString()} - "${userText}"`;
  entry.appendChild(header);

  if (data.thinking) {
    const thinkingBlock = document.createElement("pre");
    thinkingBlock.className = "agent-debug-pre";
    thinkingBlock.textContent = `[thinking]\n${data.thinking}`;
    entry.appendChild(thinkingBlock);
  }

  const rounds = Array.isArray(data.debugLog) ? data.debugLog : [];
  rounds.forEach((round) => {
    const roundBlock = document.createElement("pre");
    roundBlock.className = "agent-debug-pre";
    roundBlock.textContent = `[round ${round.round}] request options=${JSON.stringify(round.request)} tools=${round.toolCount}\n\nresponse:\n${JSON.stringify(round.response, null, 2)}`;
    entry.appendChild(roundBlock);
  });

  if (rounds.length === 0) {
    const note = document.createElement("div");
    note.className = "agent-debug-pre";
    note.textContent = "(no rounds recorded - request may have failed before reaching Ollama)";
    entry.appendChild(note);
  }

  debugPanel.appendChild(entry);
  if (debugVisible) debugPanel.scrollTop = debugPanel.scrollHeight;
}

// ---------- Chat messages + input ----------

const messagesEl = document.createElement("div");
messagesEl.className = "agent-messages";
root.appendChild(messagesEl);

const formEl = document.createElement("form");
formEl.className = "agent-input-row";

const inputEl = document.createElement("textarea");
inputEl.rows = 2;
inputEl.placeholder = "Ask the home agent (e.g. \"turn off the living room AC\")...";

const sendBtn = document.createElement("button");
sendBtn.type = "submit";
sendBtn.className = "speed-btn";
sendBtn.textContent = "Send";

formEl.appendChild(inputEl);
formEl.appendChild(sendBtn);
root.appendChild(formEl);

// Full conversation history, sent back to the server on every turn (the
// server itself is stateless between requests).
const history = [];

function addCollapsible(row, label, panelBuilder) {
  const toggle = document.createElement("button");
  toggle.className = "details-toggle agent-tool-log";
  toggle.textContent = `${label} \u25be`;

  const panel = document.createElement("div");
  panel.className = "details-panel hidden";
  panelBuilder(panel);

  toggle.addEventListener("click", () => {
    const hidden = panel.classList.toggle("hidden");
    toggle.textContent = `${label} ${hidden ? "\u25be" : "\u25b4"}`;
  });

  row.appendChild(toggle);
  row.appendChild(panel);
}

function addMessage(role, content, { toolCalls, thinking, isError } = {}) {
  const row = document.createElement("div");
  row.className = `agent-msg agent-msg-${role}${isError ? " agent-msg-error" : ""}`;

  const bubble = document.createElement("div");
  bubble.className = "agent-bubble";
  bubble.textContent = content;
  row.appendChild(bubble);

  if (thinking) {
    addCollapsible(row, "Thinking", (panel) => {
      const pre = document.createElement("pre");
      pre.className = "agent-debug-pre";
      pre.textContent = thinking;
      panel.appendChild(pre);
    });
  }

  if (toolCalls && toolCalls.length > 0) {
    addCollapsible(row, `Tool calls (${toolCalls.length})`, (panel) => {
      toolCalls.forEach((tc) => {
        const line = document.createElement("div");
        line.className = "details-row";

        const key = document.createElement("span");
        key.className = "details-key";
        key.textContent = `[${tc.round ?? "?"}] ${tc.tool}`;

        const val = document.createElement("span");
        val.className = "details-value";
        let resultPreview = tc.result || "";
        if (resultPreview.length > 300) resultPreview = `${resultPreview.slice(0, 300)}...`;
        val.textContent = `${JSON.stringify(tc.arguments)} -> ${resultPreview}`;

        line.appendChild(key);
        line.appendChild(val);
        panel.appendChild(line);
      });
    });
  }

  messagesEl.appendChild(row);
  messagesEl.scrollTop = messagesEl.scrollHeight;
  return row;
}

formEl.addEventListener("submit", async (e) => {
  e.preventDefault();
  const text = inputEl.value.trim();
  if (!text) return;

  inputEl.value = "";
  inputEl.disabled = true;
  sendBtn.disabled = true;

  history.push({ role: "user", content: text });
  addMessage("user", text);

  const thinkingRow = addMessage("assistant", "Thinking...");

  try {
    const res = await fetch("/api/agent/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ messages: history, think: thinkInput.checked }),
    });
    const data = await res.json();
    thinkingRow.remove();

    if (data.error) {
      addMessage("assistant", `Error: ${data.error}`, { isError: true });
    } else {
      history.push({ role: "assistant", content: data.reply });
      addMessage("assistant", data.reply, { toolCalls: data.toolCalls, thinking: data.thinking });
      if (data.thinkingRequested && !data.thinkingSupported && !thinkText.dataset.unsupportedNoted) {
        thinkText.textContent = "Thinking mode (not supported by current model)";
        thinkText.title = "The agent's configured model doesn't declare Ollama \"thinking\" capability, so this has no effect.";
        thinkText.dataset.unsupportedNoted = "1";
      }
    }
    logDebugEntry(text, data.error ? { debugLog: [], thinking: null } : data);
  } catch (err) {
    thinkingRow.remove();
    addMessage("assistant", `Error: ${err}`, { isError: true });
  } finally {
    inputEl.disabled = false;
    sendBtn.disabled = false;
    inputEl.focus();
  }
});

inputEl.focus();
