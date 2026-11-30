"""Agent orchestrator: bridges Ollama's tool-calling chat API to the two
local MCP servers (home-db, home-control), each spawned as a stdio
subprocess for the duration of one conversation turn.

Flask (app.py) calls run_agent(messages) synchronously per chat request.
"""

import asyncio
import json
import os
import re
import sys
from contextlib import AsyncExitStack

import requests
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

AGENT_DIR = os.path.dirname(os.path.abspath(__file__))

# Where the system prompt lives. Drop your own prompt file at this path
# (or point AGENT_SYSTEM_PROMPT at a different file) to change how the
# agent behaves; it's re-read on every request, so no restart needed.
SYSTEM_PROMPT_PATH = os.environ.get("AGENT_SYSTEM_PROMPT", os.path.join(AGENT_DIR, "system_prompt.txt"))

# Ollama is not reachable on this Pi - it runs on a separate machine on the
# same LAN. Override via env var if that machine's IP ever changes.
OLLAMA_BASE_URL = os.environ.get("OLLAMA_BASE_URL", "http://192.168.100.201:11434")
# NOTE: qwen2.5-coder:7b (the originally requested model) does NOT reliably
# emit Ollama's structured tool_calls - it just echoes the call as plain
# JSON text, which this loop can't act on. llama3.1:8b and qwen3:4b were
# verified (manually, against /api/chat) to populate tool_calls correctly;
# llama3.1:8b was chosen as the default since it does so without qwen3's
# extra "thinking" token overhead per turn.
AGENT_MODEL = os.environ.get("AGENT_MODEL", "llama3.1:8b")

# label -> [executable, *args] to launch each MCP server as a subprocess.
MCP_SERVERS = {
    "home-db": [sys.executable, os.path.join(AGENT_DIR, "db_server.py")],
    "home-control": [sys.executable, os.path.join(AGENT_DIR, "control_server.py")],
}

# Safety valve against a model that keeps calling tools forever.
MAX_TOOL_ROUNDS = 6

# Ollama outright rejects (HTTP 400) a request with "think": true for a
# model that doesn't declare "thinking" in its /api/show capabilities -
# it does NOT just silently ignore the flag. Cache the lookup per model
# for the lifetime of this process (capabilities don't change at runtime).
_thinking_capability_cache: dict[str, bool] = {}


def _model_supports_thinking(model: str) -> bool:
    if model in _thinking_capability_cache:
        return _thinking_capability_cache[model]
    supported = False
    try:
        resp = requests.post(f"{OLLAMA_BASE_URL}/api/show", json={"model": model}, timeout=15)
        resp.raise_for_status()
        capabilities = resp.json().get("capabilities") or []
        supported = "thinking" in capabilities
    except Exception:  # noqa: BLE001 - if we can't tell, play it safe and assume no
        supported = False
    _thinking_capability_cache[model] = supported
    return supported


def _load_system_prompt() -> str:
    try:
        with open(SYSTEM_PROMPT_PATH, "r", encoding="utf-8") as f:
            content = f.read().strip()
            if content:
                return content
    except OSError:
        pass
    return (
        "You are a helpful home automation assistant for a Raspberry Pi "
        "based smart home dashboard. Use the available tools to look up "
        "real device status/history and to control devices. Always check "
        "current status before making changes, and confirm what you did."
    )


def _mcp_tool_to_ollama(server_label: str, tool) -> dict:
    """Converts an MCP Tool definition into an Ollama/OpenAI-style function
    tool definition, namespacing the name with its server label so tool
    calls can be routed back to the right MCP session.
    """
    return {
        "type": "function",
        "function": {
            "name": f"{server_label}__{tool.name}",
            "description": tool.description or "",
            "parameters": tool.input_schema or {"type": "object", "properties": {}},
        },
    }


def _extract_tool_result_text(result) -> str:
    parts = []
    for item in getattr(result, "content", []) or []:
        text = getattr(item, "text", None)
        if text is not None:
            parts.append(text)
    text_out = "\n".join(parts) if parts else ""
    if not text_out:
        structured = getattr(result, "structured_content", None)
        if structured is not None:
            text_out = json.dumps(structured)
    if getattr(result, "is_error", False):
        return f"Error: {text_out}" if text_out else "Error: tool call failed"
    return text_out


# Matches the model echoing a tool call as plain text (e.g.
# {"name": "list_devices", "parameters": {}}) instead of using Ollama's
# actual structured tool_calls mechanism - seen intermittently even on
# models that otherwise call tools correctly, and dangerous because the
# model sometimes goes on to fabricate a plausible-looking "response" to
# its own fake call and confidently answer from that instead of real data.
_FAKE_TOOL_CALL_RE = re.compile(r'^\s*\{\s*"name"\s*:\s*"[^"]+"\s*,\s*"(parameters|arguments)"\s*:', re.IGNORECASE)


def _looks_like_fake_tool_call(content: str) -> bool:
    return bool(content) and bool(_FAKE_TOOL_CALL_RE.match(content.strip()))


async def _run(messages: list[dict], think: bool = False) -> dict:
    sessions = {}
    all_tools = []
    tool_log = []
    debug_log = []
    used_fake_tool_call_nudge = False

    thinking_supported = _model_supports_thinking(AGENT_MODEL)
    effective_think = think and thinking_supported

    async with AsyncExitStack() as stack:
        for label, cmd in MCP_SERVERS.items():
            params = StdioServerParameters(command=cmd[0], args=cmd[1:])
            read, write = await stack.enter_async_context(stdio_client(params))
            session = await stack.enter_async_context(ClientSession(read, write))
            await session.initialize()
            sessions[label] = session

            listed = await session.list_tools()
            for tool in listed.tools:
                all_tools.append(_mcp_tool_to_ollama(label, tool))

        full_messages = [{"role": "system", "content": _load_system_prompt()}] + messages

        for round_index in range(MAX_TOOL_ROUNDS):
            request_payload = {
                "model": AGENT_MODEL,
                "messages": full_messages,
                "tools": all_tools,
                "stream": False,
                # The model's default context (4096 tokens) is easily
                # overflowed by a single list_devices() tool result, which
                # silently truncates from the start of the conversation
                # (dropping earlier devices/messages) with no error.
                # Raised as a safety margin on top of trimming the biggest
                # offenders (list_devices) at the source - but kept modest,
                # since this machine's GPU doesn't have the VRAM for a much
                # larger KV cache (16384 reliably OOM'd here).
                # Low temperature: small local models occasionally go
                # "off script" at default sampling settings and echo a
                # fake tool call as plain text content instead of using
                # the real structured tool-calling mechanism (and have
                # been observed hallucinating entire device/response
                # details when they do). Tool calling is inherently a
                # low-creativity task, so trading variety for reliability
                # here is the right call.
                "options": {"num_ctx": 8192, "temperature": 0.2},
            }
            if effective_think:
                # Ollama hard-rejects (HTTP 400) this flag for a model
                # that doesn't declare "thinking" support - it is NOT a
                # silent no-op - so only ever send it when verified above.
                request_payload["think"] = True

            resp = requests.post(f"{OLLAMA_BASE_URL}/api/chat", json=request_payload, timeout=300)
            resp.raise_for_status()
            data = resp.json()
            message = data.get("message", {}) or {}
            tool_calls = message.get("tool_calls") or []
            thinking = message.get("thinking") or None

            debug_log.append({
                "round": round_index,
                "request": {k: v for k, v in request_payload.items() if k != "tools"},
                "toolCount": len(all_tools),
                "response": data,
            })

            if not tool_calls:
                content = message.get("content", "")
                if _looks_like_fake_tool_call(content) and not used_fake_tool_call_nudge:
                    # The model echoed a tool call (and sometimes a
                    # fabricated "response") as plain text instead of
                    # actually invoking the real tool-calling mechanism -
                    # seen intermittently even on models that otherwise do
                    # this correctly. Give it one corrective nudge rather
                    # than returning a confidently wrong, made-up answer.
                    used_fake_tool_call_nudge = True
                    full_messages.append(message)
                    full_messages.append({
                        "role": "user",
                        "content": (
                            "You wrote out a tool call as plain text instead of actually "
                            "calling the tool. Do not print JSON tool-call syntax or invent "
                            "a response yourself - use the real tool-calling mechanism, and "
                            "wait for the actual result before answering."
                        ),
                    })
                    continue

                return {
                    "reply": content,
                    "toolCalls": tool_log,
                    "thinking": thinking,
                    "thinkingRequested": think,
                    "thinkingSupported": thinking_supported,
                    "debugLog": debug_log,
                }

            full_messages.append(message)

            for call in tool_calls:
                fn = call.get("function", {}) or {}
                full_name = fn.get("name", "")
                label, _, tool_name = full_name.partition("__")
                args = fn.get("arguments") or {}
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except ValueError:
                        args = {}

                session = sessions.get(label)
                if session is None:
                    result_text = f"Error: unknown tool server '{label}' for tool '{full_name}'"
                else:
                    try:
                        result = await session.call_tool(tool_name, args)
                        result_text = _extract_tool_result_text(result)
                    except Exception as exc:  # noqa: BLE001 - surface any tool failure to the model
                        result_text = f"Error calling {full_name}({args}): {exc}"

                tool_log.append({
                    "round": round_index,
                    "tool": full_name,
                    "arguments": args,
                    "result": result_text,
                })
                full_messages.append({"role": "tool", "content": result_text})

        return {
            "reply": "Reached the maximum number of tool-call rounds without a final answer.",
            "toolCalls": tool_log,
            "thinking": None,
            "thinkingRequested": think,
            "thinkingSupported": thinking_supported,
            "debugLog": debug_log,
        }


def run_agent(messages: list[dict], think: bool = False) -> dict:
    """Synchronous entry point for Flask: runs one full agent turn
    (spawning fresh MCP server subprocesses) and returns
    {"reply": str, "toolCalls": [...], "thinking": str|None,
    "thinkingRequested": bool, "thinkingSupported": bool, "debugLog": [...]}.
    """
    return asyncio.run(_run(messages, think=think))
