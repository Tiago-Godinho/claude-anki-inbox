#!/usr/bin/env python3
"""Hourly job, run by launchd: deliver queued cards, move approved cards out of the Inbox, and,
if state/report.json is set up, send the number of waiting cards to a URL (see the README)."""
from __future__ import annotations

import json
import logging
import logging.handlers
import os
import sqlite3
import subprocess
import time
import urllib.parse
import urllib.request
from pathlib import Path

from anki_inbox import ankiconnect as anki
from anki_inbox.inbox import INBOX, Inbox

ROOT = Path(__file__).resolve().parent
STATE = Path(os.environ.get("ANKI_INBOX_STATE", ROOT / "state"))
ANKI2 = Path.home() / "Library" / "Application Support" / "Anki2"
REPORT_EVERY = 6 * 3600  # re-send an unchanged count this often, so the receiver knows it's fresh

log = logging.getLogger("anki_inbox")
_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # receivers are usually on your own network


def count_offline(profile: str):
    """Count waiting cards straight from the collection file. Only safe while Anki is closed."""
    path = ANKI2 / profile / "collection.anki2"
    if not path.exists():
        return None
    uri = "file:" + urllib.parse.quote(str(path)) + "?mode=ro&immutable=1"
    connection = sqlite3.connect(uri, uri=True)
    try:
        # Anki declares deck names with its own case-insensitive collation.
        connection.create_collation("unicase", lambda a, b: (a.casefold() > b.casefold()) - (a.casefold() < b.casefold()))
        row = connection.execute(
            "select count() from cards c join decks d on c.did = d.id where d.name = ? and c.queue = 0",
            (INBOX.replace("::", "\x1f"),),
        ).fetchone()
        return row[0]
    finally:
        connection.close()


def anki_process_running() -> bool:
    return subprocess.run(["/usr/bin/pgrep", "-x", "Anki"], capture_output=True).returncode == 0


def report(inbox: Inbox, waiting: int):
    """POST the waiting count to the URL in state/report.json when it has changed or gone stale."""
    config_file = STATE / "report.json"
    if not config_file.exists():
        return
    status = inbox.read_status()
    if status.get("reported_waiting") == waiting and time.time() - status.get("reported_at", 0) < REPORT_EVERY:
        return
    try:
        config = json.loads(config_file.read_text())
        headers = {"Content-Type": "application/json"}
        if config.get("token"):
            headers["Authorization"] = f"Bearer {config['token']}"
        body = json.dumps({"waiting": waiting, "counted_at": int(status.get("counted_at", time.time()))}).encode()
        request = urllib.request.Request(config["url"], data=body, headers=headers)
    except (ValueError, KeyError, AttributeError) as e:
        log.warning('state/report.json should look like {"url": "...", "token": "..."}: %r', e)
        return
    try:
        with _opener.open(request, timeout=10):
            pass
    except OSError as e:
        log.warning("couldn't report the waiting count: %s", e)
        return
    inbox.write_status(reported_waiting=waiting, reported_at=time.time())


def main():
    STATE.mkdir(parents=True, exist_ok=True)
    handler = logging.handlers.RotatingFileHandler(STATE / "tidy.log", maxBytes=512_000, backupCount=1)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    log.addHandler(handler)
    log.setLevel(logging.INFO)

    inbox = Inbox(STATE)
    waiting = None
    # Only open Anki ourselves when queued cards need delivering.
    if anki.is_up() or (inbox.has_queue() and inbox.connect()):
        result = inbox.tidy()
        waiting = result["waiting"]
        if result["moved"] or result["delivered"]:
            log.info("tidy: moved %d approved, delivered %d queued", result["moved"], result["delivered"])
    elif not anki_process_running():
        profile = inbox.read_status().get("profile")
        if profile:
            try:
                waiting = count_offline(profile)
            except sqlite3.Error as e:
                log.warning("couldn't read the collection: %s", e)
            if waiting is not None:
                inbox.write_status(waiting=waiting, counted_at=time.time())
    if waiting is None:
        waiting = inbox.read_status().get("waiting")
    if waiting is not None:
        report(inbox, waiting)


if __name__ == "__main__":
    main()
