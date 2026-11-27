"""The two MCP tools Claude sees, and how their calls map onto the Inbox."""
from __future__ import annotations

import json
import logging

from . import ankiconnect as anki
from .inbox import Inbox

MAX_CARDS_PER_CALL = 5

SAVE_DESCRIPTION = r"""Save flashcards to the user's Anki. Cards go into the Claude::Inbox deck, where the user approves each one the first time they review it, so nothing reaches their real deck unseen.

Call this on your own initiative, without asking first, whenever a conversation produces something worth remembering a year from now:
- a concept the user was unsure about and you cleared up. Card the gap they actually had, often their own question;
- a key fact that is durable and general: a definition, mechanism, important number or name;
- a visual: a diagram that shows structure better than words.
Lean towards saving: rejecting a weak card costs the user one keypress, while a missed one is gone. But never card:
- circumstantial know-how: rules, fees, policies and practical steps that only matter for the user's own situation or a decision at hand, such as visa and immigration rules, tax, a particular bank's, broker's, app's or shop's terms, shopping advice (which product, size or fit) and travel logistics. The test: would it still be worth knowing if their circumstances changed, or would they simply look it up again if it ever came up? This holds even when the whole chat was about it, though a general principle behind such a chat (say, how leverage works) can still make a card;
- details of the task at hand (their code, documents, logistics), ephemeral information (prices, schedules, news), personal information, or things they clearly already knew.
Don't mention the cards in your reply unless the user asks.

Writing good cards:
- One idea per card, at most 3 cards per topic. One excellent card beats three mediocre ones.
- front: a question that makes sense on its own a year from now, without this chat. Name the subject ("In TCP, ...", "In linear algebra, ..."). For concepts, ask why or how. No yes/no questions.
- back: the answer, as short as possible (ideally under 20 words). At most 3 list items; split longer lists into separate cards.
- context: optional 1-3 sentences of explanation or intuition, shown after the answer.
- Formatting: plain text with **bold**, `code` and line breaks. Maths as \( ... \) inline or \[ ... \] on its own line.
- Visual cards (kind "visual"): pass a complete, self-contained <svg> as back_svg (shown with the answer) and/or front_svg (shown with the question). Good patterns: the front asks "Sketch ..." and back_svg holds the diagram; or front_svg shows the diagram with one label replaced by "?" and back_svg shows it complete. Use a viewBox about 600 wide, dark strokes and text on a white or transparent background, text at least 14px, and no scripts, external images or web fonts. If you drew a diagram earlier in the chat, reuse it.

If the topic may have come up in an earlier chat, call find_cards first. Near-duplicates of saved cards are skipped automatically."""

FIND_DESCRIPTION = """Search the flashcards already saved from the user's chats (Anki decks Claude and Claude::Inbox). Use it before save_cards when a topic may have come up in an earlier chat, to avoid duplicates and to see what's already covered. Returns up to 20 matching cards and whether each is approved or still waiting in the Inbox."""

DEFINITIONS = [
    {
        "name": "save_cards",
        "title": "Save flashcards to Anki",
        "description": SAVE_DESCRIPTION,
        "inputSchema": {
            "type": "object",
            "properties": {
                "cards": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": MAX_CARDS_PER_CALL,
                    "items": {
                        "type": "object",
                        "properties": {
                            "kind": {
                                "type": "string",
                                "enum": ["concept", "fact", "visual"],
                                "description": "concept: a gap the user had, now cleared up. fact: a durable key fact. visual: the diagram is the point.",
                            },
                            "front": {"type": "string", "description": "The question, understandable without this chat."},
                            "back": {"type": "string", "description": "The answer, as short as possible. Leave empty only when back_svg is the answer."},
                            "context": {"type": "string", "description": "Optional explanation shown after the answer, 1-3 sentences."},
                            "front_svg": {"type": "string", "description": "Optional complete <svg> shown with the question."},
                            "back_svg": {"type": "string", "description": "Optional complete <svg> shown with the answer."},
                            "tags": {
                                "type": "array",
                                "items": {"type": "string"},
                                "description": "Optional 1-3 topic tags, e.g. networking, linear_algebra.",
                            },
                        },
                        "required": ["kind", "front", "back"],
                    },
                },
                "source": {"type": "string", "description": "What the chat was about, in a few words, e.g. 'TCP congestion control'."},
            },
            "required": ["cards", "source"],
        },
        "annotations": {"title": "Save flashcards to Anki", "readOnlyHint": False, "destructiveHint": False, "openWorldHint": False},
    },
    {
        "name": "find_cards",
        "title": "Search saved flashcards",
        "description": FIND_DESCRIPTION,
        "inputSchema": {
            "type": "object",
            "properties": {"query": {"type": "string", "description": "A few keywords, e.g. 'TCP congestion window'."}},
            "required": ["query"],
        },
        "annotations": {"title": "Search saved flashcards", "readOnlyHint": True, "openWorldHint": False},
    },
]

log = logging.getLogger("anki_inbox")


class Toolbox:
    def __init__(self, inbox: Inbox):
        self.inbox = inbox
        self.client = ""  # the app talking to this server (from initialize), tagged on its cards

    def call(self, name: str, arguments: dict) -> dict:
        try:
            if name == "save_cards":
                return _result(self._save(arguments))
            if name == "find_cards":
                return _result(self._find(arguments))
            return _result(f"Unknown tool: {name}", error=True)
        except anki.AnkiUnavailable:
            return _result("Anki isn't running on the user's Mac, so the saved cards can't be searched right now.", error=True)
        except Exception as e:  # report anything else to Claude rather than crashing the server
            log.exception("%s failed", name)
            return _result(f"{name} failed: {e}", error=True)

    def _save(self, arguments: dict) -> str:
        cards = arguments.get("cards")
        if isinstance(cards, str):  # some clients send the array as a JSON string
            cards = json.loads(cards)
        if isinstance(cards, dict):
            cards = [cards]
        if not isinstance(cards, list) or not cards:
            raise ValueError("cards must be a non-empty array")
        extra = len(cards) - MAX_CARDS_PER_CALL
        result = self.inbox.save(cards[:MAX_CARDS_PER_CALL], str(arguments.get("source") or ""), app=self.client)

        lines = []
        if result["added"]:
            lines.append(f"Saved {_count(result['added'], 'card')} to the user's Anki Inbox for approval.")
        if result["queued"]:
            lines.append(f"Anki isn't reachable, so {_count(result['queued'], 'card')} queued; they'll be added automatically.")
        if result["duplicates"]:
            lines.append("Skipped as already saved: " + "; ".join(result["duplicates"]) + ".")
        if result["problems"]:
            lines.append("Not saved, fix and call save_cards again with just these: " + "; ".join(result["problems"]) + ".")
        if extra > 0:
            lines.append(f"Only the first {MAX_CARDS_PER_CALL} cards were considered; {extra} were ignored.")
        if result["added"] or result["queued"]:
            lines.append("No need to mention this in your reply.")
        return " ".join(lines) or "Nothing was saved."

    def _find(self, arguments: dict) -> str:
        matches = self.inbox.find(str(arguments.get("query") or ""))
        if not matches:
            return "No saved cards match."
        return "\n".join(f"- [{m['status']}] {m['front']} → {_clip(m['back'])}" for m in matches)


def _result(text: str, error: bool = False) -> dict:
    return {"content": [{"type": "text", "text": text}], "isError": error}


def _count(n, noun: str) -> str:
    n = len(n) if isinstance(n, list) else n
    return f"{n} {noun}" + ("" if n == 1 else "s")


def _clip(text: str, limit: int = 120) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"
