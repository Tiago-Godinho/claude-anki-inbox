"""Claude Inbox pacing: sets how many new cards the Claude::Inbox deck shows each day.

The number grows with the log of the days since you last approved a card (see pacing.py), so
coming back after a few days shows a handful more cards rather than everything at once.
It runs when your profile opens and whenever you go back to the deck list. Settings: Tools →
Add-ons → Claude Inbox pacing → Config. Part of https://github.com/Tiago-Godinho/claude-anki-inbox
"""
import json
from pathlib import Path

from aqt import gui_hooks, mw

from . import pacing

INBOX = "Claude::Inbox"
PRESET = "Claude Inbox"  # only this preset is touched
APPROVED_WITHIN = '"note:Claude Card" introduced:{}'
STATE = Path(__file__).with_name("user_files") / "today.json"


def _settings():
    config = mw.addonManager.getConfig(__name__) or {}
    return (
        int(config.get("new_cards_on_a_normal_day", pacing.BASE)),
        int(config.get("most_new_cards_in_a_day", pacing.MOST)),
    )


def _read_state():
    try:
        return json.loads(STATE.read_text())
    except (OSError, ValueError):
        return {}


def _write_state(state):
    STATE.parent.mkdir(exist_ok=True)
    STATE.write_text(json.dumps(state))


def apply_limit(*_args):
    col = mw.col
    if col is None:
        return
    try:
        deck = col.decks.by_name(INBOX)
        if not deck:
            return
        config = col.decks.config_dict_for_deck_id(deck["id"])
        if config.get("name") != PRESET:
            return  # the Inbox was moved to another preset by hand: leave it alone
        settings = _settings()
        saved = _read_state()

        def compute():
            days = pacing.days_since_last_approval(lambda n: bool(col.find_cards(APPROVED_WITHIN.format(n))))
            return pacing.daily_limit(days, *settings)

        limit, state = pacing.limit_for_today(col.sched.today, settings, saved, compute)
        if state != saved:
            _write_state(state)
        if config["new"]["perDay"] != limit:
            config["new"]["perDay"] = limit
            col.decks.update_config(config)
    except Exception as error:  # never get in the way of studying
        print(f"claude_inbox_pacing: {error!r}")


def _on_state_change(new_state, _old_state):
    if new_state in ("deckBrowser", "overview"):
        apply_limit()


gui_hooks.profile_did_open.append(apply_limit)
gui_hooks.state_will_change.append(_on_state_change)
