"""An in-memory stand-in for AnkiConnect, covering just the actions this project uses."""
from __future__ import annotations

import base64
import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class FakeAnki:
    def __init__(self):
        self.models = {}
        self.decks = {"Default": 1}
        self.configs = {1: {"id": 1, "name": "Default", "new": {"perDay": 20}}}
        self.deck_config = {}
        self.notes = {}
        self.cards = {}
        self.media = {}
        self.calls = []
        self._next = 1000
        self._lock = threading.Lock()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    # -- test helpers ---------------------------------------------------------

    def review(self, front_contains: str):
        """Pretend the user answered the card whose front contains this text."""
        for note in self.notes.values():
            if front_contains in note["fields"]["Front"]:
                self.cards[note["card"]]["new"] = False

    def notes_in(self, deck: str) -> list:
        return [n for n in self.notes.values() if self.cards[n["card"]]["deck"] == deck]

    # -- protocol --------------------------------------------------------------

    def _handler(self):
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                try:
                    with fake._lock:
                        result, error = fake.dispatch(request["action"], request.get("params", {})), None
                except Exception as e:  # mirror AnkiConnect: errors come back in the body
                    result, error = None, str(e)
                body = json.dumps({"result": result, "error": error}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        return Handler

    def _id(self) -> int:
        self._next += 1
        return self._next

    def dispatch(self, action: str, p: dict):
        self.calls.append(action)
        if action == "version":
            return 6
        if action == "getActiveProfile":
            return "User 1"
        if action == "sync":
            raise Exception("sync: auth not configured")
        if action == "modelNames":
            return list(self.models)
        if action == "createModel":
            template = p["cardTemplates"][0]
            self.models[p["modelName"]] = {
                "fields": p["inOrderFields"],
                "css": p["css"],
                "templates": {template["Name"]: {"Front": template["Front"], "Back": template["Back"]}},
            }
            return {"name": p["modelName"]}
        if action == "modelTemplates":
            return self.models[p["modelName"]]["templates"]
        if action == "modelStyling":
            return {"css": self.models[p["modelName"]]["css"]}
        if action == "updateModelTemplates":
            self.models[p["model"]["name"]]["templates"].update(p["model"]["templates"])
            return None
        if action == "updateModelStyling":
            self.models[p["model"]["name"]]["css"] = p["model"]["css"]
            return None
        if action == "deckNames":
            return list(self.decks)
        if action == "createDeck":
            self.decks.setdefault(p["deck"], self._id())
            return self.decks[p["deck"]]
        if action == "cloneDeckConfigId":
            config_id = self._id()
            self.configs[config_id] = json.loads(json.dumps(self.configs[int(p["cloneFrom"])]))
            self.configs[config_id].update(id=config_id, name=p["name"])
            return config_id
        if action == "setDeckConfigId":
            for deck in p["decks"]:
                self.deck_config[deck] = p["configId"]
            return True
        if action == "getDeckConfig":
            return json.loads(json.dumps(self.configs[self.deck_config.get(p["deck"], 1)]))
        if action == "saveDeckConfig":
            self.configs[p["config"]["id"]] = p["config"]
            return True
        if action == "storeMediaFile":
            self.media[p["filename"]] = base64.b64decode(p["data"]).decode()
            return p["filename"]
        if action == "addNote":
            note = p["note"]
            if note["modelName"] not in self.models:
                raise Exception(f"model was not found: {note['modelName']}")
            if note["deckName"] not in self.decks:
                raise Exception(f"deck was not found: {note['deckName']}")
            first = note["fields"]["Front"]
            if any(n["fields"]["Front"] == first and n["model"] == note["modelName"] for n in self.notes.values()):
                raise Exception("cannot create note because it is a duplicate")
            note_id, card_id = self._id(), self._id()
            self.notes[note_id] = {"model": note["modelName"], "fields": dict(note["fields"]), "tags": list(note["tags"]), "card": card_id}
            self.cards[card_id] = {"note": note_id, "deck": note["deckName"], "new": True, "suspended": False}
            return note_id
        if action == "findNotes":
            return [nid for nid, n in self.notes.items() if self._matches(self.cards[n["card"]], p["query"])]
        if action == "notesInfo":
            return [
                {
                    "noteId": nid,
                    "modelName": self.notes[nid]["model"],
                    "tags": self.notes[nid]["tags"],
                    "fields": {name: {"value": value, "order": i} for i, (name, value) in enumerate(self.notes[nid]["fields"].items())},
                    "cards": [self.notes[nid]["card"]],
                }
                for nid in p["notes"]
            ]
        if action == "findCards":
            return [cid for cid, c in self.cards.items() if self._matches(c, p["query"])]
        if action == "changeDeck":
            for cid in p["cards"]:
                self.cards[cid]["deck"] = p["deck"]
            return None
        raise Exception(f"unsupported action: {action}")

    def _matches(self, card: dict, query: str) -> bool:
        note = self.notes[card["note"]]
        for token in re.findall(r'-?"[^"]*"|-?\S+', query):
            negate = token.startswith("-")
            term = token.lstrip("-").strip('"')
            if term.startswith("deck:"):
                deck = term[5:]
                ok = card["deck"] == deck or card["deck"].startswith(deck + "::")
            elif term.startswith("note:"):
                ok = note["model"] == term[5:]
            elif term == "is:new":
                ok = card["new"]
            elif term == "is:suspended":
                ok = card["suspended"]
            else:
                raise Exception(f"fake can't search for {term!r}")
            if ok == negate:
                return False
        return True
