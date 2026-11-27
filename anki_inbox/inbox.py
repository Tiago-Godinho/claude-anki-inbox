"""Everything that touches Anki: one-time setup, saving cards, searching, and tidying the Inbox."""
from __future__ import annotations

import base64
import datetime as dt
import difflib
import fcntl
import json
import logging
import re
import time
from contextlib import contextmanager
from pathlib import Path

from . import ankiconnect as anki
from .cards import CardError, Note, build_note, normalize, plain

MODEL = "Claude Card"
DECK = "Claude"
INBOX = "Claude::Inbox"
PRESET = "Claude Inbox"
FIELDS = ["Front", "Back", "Front Image", "Back Image", "Context", "Source"]
TEMPLATE = "Recall"
NEW_PER_DAY = 12  # a starting point; the claude_inbox_pacing Anki add-on sets it each day
# A card counts as already saved when its normalised front matches one exactly, or when both
# the front and the answer are this similar (short questions that differ by one word, like
# "why is the sky blue?" and "why is the sea blue?", score about 0.9 on the front alone).
NEAR_FRONT = 0.9
NEAR_BACK = 0.6
RELAUNCH_AFTER = 600  # seconds to wait before trying to open Anki again after it failed to come up
TEMPLATES = Path(__file__).with_name("templates")

WELCOME = {
    "kind": "fact",
    "front": "Claude saved this card from one of your chats. How do you approve it, fix it, or reject it?",
    "back": "Approve: answer it as usual. Fix: edit it (E). Reject: delete it (More → Delete Note).",
    "context": "Cards from your chats wait in Claude::Inbox until you've seen them once. "
    "Approved cards move to the Claude deck on their own.",
    "tags": ["meta"],
}

log = logging.getLogger("anki_inbox")


class Inbox:
    def __init__(self, state_dir: Path, launch: bool = True):
        self.state = Path(state_dir)
        self.state.mkdir(parents=True, exist_ok=True)
        self.launch = launch
        self.queue_file = self.state / "queue.jsonl"
        self.status_file = self.state / "status.json"

    # -- connection --------------------------------------------------------

    def connect(self) -> bool:
        """True if AnkiConnect answers, opening Anki first unless that failed recently."""
        if anki.is_up():
            return True
        if not self.launch or time.time() < self.read_status().get("launch_failed_at", 0) + RELAUNCH_AFTER:
            return False
        if anki.ensure_running(launch=True):
            return True
        self.write_status(launch_failed_at=time.time())
        return False

    # -- public operations -------------------------------------------------

    def save(self, cards: list, source: str, app: str = "") -> dict:
        """Add drafted cards to the Inbox, or queue them if Anki can't be reached."""
        today = dt.date.today()
        valid, notes, problems = [], [], []
        for number, card in enumerate(cards, 1):
            try:
                notes.append(build_note(card, source, today, app))
                valid.append(card)
            except CardError as e:
                problems.append(f"card {number}: {e}")
        result = {"added": [], "duplicates": [], "problems": problems, "queued": 0}
        if not notes:
            return result
        with self._lock():
            if not self.connect():
                self._enqueue(valid, source, today, app)
                result["queued"] = len(notes)
                return result
            self.ensure_setup()
            self._flush_queue()
            result["added"], result["duplicates"] = self._add(notes)
            self._tidy()
        self._sync()
        return result

    def find(self, query: str, limit: int = 20) -> list:
        """Saved cards matching the query's words, best matches first."""
        words = [w for w in re.findall(r"\w+", query.lower()) if len(w) > 1]
        if not words:
            return []
        if not self.connect():
            raise anki.AnkiUnavailable("Anki isn't running")
        waiting = set(anki.invoke("findNotes", query=f'"note:{MODEL}" "deck:{INBOX}"'))
        scored = []
        for note in self._notes():
            text = " ".join(plain(note["fields"][name]["value"]) for name in ("Front", "Back", "Context")).lower()
            score = sum(word in text for word in words)
            if score:
                scored.append((score, note))
        scored.sort(key=lambda pair: -pair[0])
        return [
            {
                "front": plain(note["fields"]["Front"]["value"]),
                "back": plain(note["fields"]["Back"]["value"]),
                "status": "waiting in Inbox" if note["noteId"] in waiting else "approved",
            }
            for _, note in scored[:limit]
        ]

    def tidy(self) -> dict:
        """Deliver queued cards, move approved cards out of the Inbox, and count what's waiting."""
        with self._lock():
            self.ensure_setup()
            delivered = self._flush_queue()
            result = self._tidy()
        result["delivered"] = delivered
        return result

    def has_queue(self) -> bool:
        return self.queue_file.exists() and self.queue_file.stat().st_size > 0

    # -- setup -------------------------------------------------------------

    def ensure_setup(self) -> list:
        """Create the note type and decks if missing, and keep the card design in sync."""
        changes = []
        front = (TEMPLATES / "front.html").read_text().strip()
        back = (TEMPLATES / "back.html").read_text().strip()
        css = (TEMPLATES / "style.css").read_text().strip()
        if MODEL not in anki.invoke("modelNames"):
            anki.invoke(
                "createModel",
                modelName=MODEL,
                inOrderFields=FIELDS,
                css=css,
                isCloze=False,
                cardTemplates=[{"Name": TEMPLATE, "Front": front, "Back": back}],
            )
            changes.append(f"created note type {MODEL}")
        else:
            current = anki.invoke("modelTemplates", modelName=MODEL).get(TEMPLATE, {})
            if current.get("Front", "").strip() != front or current.get("Back", "").strip() != back:
                anki.invoke("updateModelTemplates", model={"name": MODEL, "templates": {TEMPLATE: {"Front": front, "Back": back}}})
                changes.append("updated the card templates")
            if anki.invoke("modelStyling", modelName=MODEL).get("css", "").strip() != css:
                anki.invoke("updateModelStyling", model={"name": MODEL, "css": css})
                changes.append("updated the card styling")

        decks = anki.invoke("deckNames")
        if DECK not in decks:
            anki.invoke("createDeck", deck=DECK)
            changes.append(f"created deck {DECK}")
        if INBOX not in decks:
            anki.invoke("createDeck", deck=INBOX)
            self._configure_inbox()
            self._add([build_note(WELCOME, "Welcome", dt.date.today())])
            changes.append(f"created deck {INBOX} with a welcome card")
        try:
            self.write_status(profile=anki.invoke("getActiveProfile"))
        except anki.AnkiError:
            pass
        for change in changes:
            log.info("setup: %s", change)
        return changes

    def _configure_inbox(self):
        """Give the Inbox its own preset, whose new-card limit the pacing add-on adjusts daily."""
        try:
            config_id = anki.invoke("cloneDeckConfigId", name=PRESET, cloneFrom=1)
            if not config_id:
                return
            anki.invoke("setDeckConfigId", decks=[INBOX], configId=config_id)
            config = anki.invoke("getDeckConfig", deck=INBOX)
            config["new"]["perDay"] = NEW_PER_DAY
            anki.invoke("saveDeckConfig", config=config)
        except (anki.AnkiError, KeyError, TypeError) as e:
            # The default preset still works; it just shows fewer new cards a day.
            log.warning("couldn't configure the Inbox preset: %s", e)

    # -- internals (callers hold the lock) ------------------------------------

    def _notes(self) -> list:
        ids = anki.invoke("findNotes", query=f'"note:{MODEL}"')
        notes = []
        for start in range(0, len(ids), 500):
            notes.extend(anki.invoke("notesInfo", notes=ids[start:start + 500]))
        return notes

    def _add(self, notes: list) -> tuple:
        """Add notes that aren't already saved. Returns (added fronts, duplicate descriptions)."""
        existing = {
            normalize(n["fields"]["Front"]["value"]): (plain(n["fields"]["Front"]["value"]), normalize(n["fields"]["Back"]["value"]))
            for n in self._notes()
        }
        added, duplicates = [], []
        for note in notes:
            key, back = normalize(note.front), normalize(note.fields["Back"])
            match = _similar(key, back, existing)
            if match is not None:
                duplicates.append(f"“{plain(note.front)}” (already saved as “{match}”)")
                continue
            for item in note.media:
                data = base64.b64encode(item.svg.encode("utf-8")).decode("ascii")
                anki.invoke("storeMediaFile", filename=item.filename, data=data)
            try:
                anki.invoke(
                    "addNote",
                    note={
                        "deckName": INBOX,
                        "modelName": MODEL,
                        "fields": note.fields,
                        "tags": note.tags,
                        "options": {"allowDuplicate": False},
                    },
                )
            except anki.AnkiError as e:
                if "duplicate" not in str(e).lower():
                    raise
                duplicates.append(f"“{plain(note.front)}” (already in Anki)")
                continue
            existing[key] = (plain(note.front), back)
            added.append(plain(note.front))
            log.info("added: %s", plain(note.front))
        return added, duplicates

    def _tidy(self) -> dict:
        approved = anki.invoke("findCards", query=f'"deck:{INBOX}" -is:new')
        if approved:
            anki.invoke("changeDeck", cards=approved, deck=DECK)
        waiting = len(anki.invoke("findCards", query=f'"deck:{INBOX}" is:new -is:suspended'))
        self.write_status(waiting=waiting, counted_at=time.time())
        return {"moved": len(approved), "waiting": waiting}

    def _enqueue(self, cards: list, source: str, day: dt.date, app: str = ""):
        entry = {"source": source, "date": day.isoformat(), "app": app, "cards": cards}
        with open(self.queue_file, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")
        log.info("queued %d cards (Anki unreachable)", len(cards))

    def _flush_queue(self) -> int:
        if not self.has_queue():
            return 0
        notes = []
        for line in self.queue_file.read_text(encoding="utf-8").splitlines():
            try:
                entry = json.loads(line)
                day = dt.date.fromisoformat(entry["date"])
                for card in entry["cards"]:
                    notes.append(build_note(card, entry["source"], day, entry.get("app", "")))
            except (ValueError, KeyError, TypeError, CardError) as e:
                log.warning("dropping an unreadable queue entry: %s", e)
        added, _ = self._add(notes)
        self.queue_file.unlink()
        log.info("delivered %d queued cards", len(added))
        return len(added)

    def _sync(self):
        """Push changes to AnkiWeb when the user has signed in there; otherwise do nothing."""
        try:
            anki.invoke("sync", timeout=60)
        except (anki.AnkiError, anki.AnkiUnavailable) as e:
            log.debug("sync skipped: %s", e)

    @contextmanager
    def _lock(self):
        # The MCP server and the hourly job both write to Anki and the queue.
        with open(self.state / "lock", "w") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(handle, fcntl.LOCK_UN)

    # -- status file ---------------------------------------------------------

    def read_status(self) -> dict:
        try:
            return json.loads(self.status_file.read_text())
        except (OSError, ValueError):
            return {}

    def write_status(self, **values):
        status = self.read_status()
        status.update(values)
        tmp = self.status_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(status, indent=2))
        tmp.replace(self.status_file)


def _similar(key: str, back: str, existing: dict):
    """The saved front that this card duplicates, if any. `existing` maps fronts to (text, back)."""
    if not key:
        return None
    if key in existing:
        return existing[key][0]
    if not back:
        return None  # e.g. a "Sketch ..." card whose answer is the diagram: exact matches only
    for other, (front, other_back) in existing.items():
        if other_back and _ratio(key, other) >= NEAR_FRONT and _ratio(back, other_back) >= NEAR_BACK:
            return front
    return None


def _ratio(a: str, b: str) -> float:
    matcher = difflib.SequenceMatcher(None, a, b, autojunk=False)
    return matcher.ratio() if matcher.real_quick_ratio() >= NEAR_BACK and matcher.quick_ratio() >= NEAR_BACK else 0.0
