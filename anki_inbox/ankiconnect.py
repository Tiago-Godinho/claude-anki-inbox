"""Minimal client for the AnkiConnect add-on (https://foosoft.net/projects/anki-connect/)."""
from __future__ import annotations

import json
import os
import subprocess
import time
import urllib.error
import urllib.request

URL = os.environ.get("ANKI_INBOX_URL", "http://127.0.0.1:8765")

# Bypass any system proxy: AnkiConnect only ever listens locally.
_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class AnkiUnavailable(Exception):
    """Anki isn't running, or AnkiConnect isn't answering."""


class AnkiError(Exception):
    """AnkiConnect answered with an error."""


def invoke(action: str, timeout: float = 15, **params):
    payload = json.dumps({"action": action, "version": 6, "params": params}).encode("utf-8")
    request = urllib.request.Request(URL, data=payload, headers={"Content-Type": "application/json"})
    try:
        with _opener.open(request, timeout=timeout) as response:
            body = json.load(response)
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise AnkiUnavailable(str(e)) from e
    if not isinstance(body, dict) or "error" not in body or "result" not in body:
        raise AnkiError(f"unexpected response to {action}: {body!r}")
    if body["error"] is not None:
        raise AnkiError(f"{action}: {body['error']}")
    return body["result"]


def is_up() -> bool:
    try:
        invoke("version", timeout=2)
        return True
    except (AnkiUnavailable, AnkiError):
        return False


def ensure_running(launch: bool = True, wait: float = 25) -> bool:
    """Return True once AnkiConnect answers, opening Anki in the background if allowed."""
    if is_up():
        return True
    if not launch:
        return False
    subprocess.run(["/usr/bin/open", "-g", "-a", "Anki"], capture_output=True)
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        time.sleep(0.7)
        if is_up():
            return True
    return False
