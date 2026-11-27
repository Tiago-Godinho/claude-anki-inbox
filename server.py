#!/usr/bin/env python3
"""MCP server over stdio that gives Claude Desktop (and Antigravity) the save_cards and find_cards tools.

Each app starts its own copy from its config (claude_desktop_config.json, ~/.gemini/config/mcp_config.json);
the copies share state/ through a lock. It speaks newline-delimited
JSON-RPC 2.0 on stdin/stdout, so nothing else may be printed to stdout; logs go to state/.
"""
from __future__ import annotations

import json
import logging
import logging.handlers
import os
import sys
from pathlib import Path

from anki_inbox.inbox import Inbox
from anki_inbox.tools import DEFINITIONS, Toolbox

ROOT = Path(__file__).resolve().parent
STATE = Path(os.environ.get("ANKI_INBOX_STATE", ROOT / "state"))
SERVER_INFO = {"name": "anki-inbox", "version": "1.0.0"}
DEFAULT_PROTOCOL = "2025-06-18"
INSTRUCTIONS = (
    "Use save_cards on your own whenever a chat clears up a concept for the user, surfaces a durable key fact, "
    "or produces a diagram worth seeing again. Never for circumstantial know-how that only matters to the user's "
    "own situation, such as visa rules, a company's fees or terms, or shopping advice. The user approves every "
    "card in Anki later, so don't ask first and don't mention it in your reply."
)

log = logging.getLogger("anki_inbox")


def handle(message: dict, toolbox: Toolbox):
    """The JSON-RPC reply to one message, or None for notifications."""
    if not isinstance(message, dict) or "method" not in message:
        return _error(message.get("id") if isinstance(message, dict) else None, -32600, "Invalid request")
    if "id" not in message:
        return None  # notifications/initialized, notifications/cancelled, ...
    method, params, request_id = message["method"], message.get("params") or {}, message["id"]
    if method == "initialize":
        client = params.get("clientInfo") or {}
        toolbox.client = str(client.get("name") or "") if isinstance(client, dict) else ""
        log.info("client: %s %s", toolbox.client or "unknown", client.get("version", "") if isinstance(client, dict) else "")
        return _reply(request_id, {
            "protocolVersion": params.get("protocolVersion") or DEFAULT_PROTOCOL,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": SERVER_INFO,
            "instructions": INSTRUCTIONS,
        })
    if method == "ping":
        return _reply(request_id, {})
    if method == "tools/list":
        return _reply(request_id, {"tools": DEFINITIONS})
    if method == "tools/call":
        name = params.get("name")
        log.info("tools/call %s from %s", name, toolbox.client or "unknown")
        return _reply(request_id, toolbox.call(name, params.get("arguments") or {}))
    return _error(request_id, -32601, f"Method not found: {method}")


def _reply(request_id, result: dict) -> dict:
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def _error(request_id, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


def _send(payload):
    sys.stdout.write(json.dumps(payload) + "\n")
    sys.stdout.flush()


def main():
    STATE.mkdir(parents=True, exist_ok=True)
    handler = logging.handlers.RotatingFileHandler(STATE / "server.log", maxBytes=512_000, backupCount=1)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    log.addHandler(handler)
    log.setLevel(logging.INFO)
    sys.stdin.reconfigure(encoding="utf-8")

    toolbox = Toolbox(Inbox(STATE, launch=not os.environ.get("ANKI_INBOX_NO_LAUNCH")))
    log.info("server started")
    for line in iter(sys.stdin.readline, ""):
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except ValueError:
            _send(_error(None, -32700, "Parse error"))
            continue
        if isinstance(message, list):  # JSON-RPC batch (older protocol versions)
            replies = [r for r in (handle(m, toolbox) for m in message) if r is not None]
            if replies:
                _send(replies)
        else:
            reply = handle(message, toolbox)
            if reply is not None:
                _send(reply)
    log.info("server stopped")


if __name__ == "__main__":
    main()
