"""The Anki add-on that paces new cards: the arithmetic, and the glue run against a stand-in for Anki."""
import copy
import importlib.util
import json
import shutil
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

ADDON = Path(__file__).resolve().parent.parent / "anki_addon"

_spec = importlib.util.spec_from_file_location("pacing", ADDON / "pacing.py")
pacing = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pacing)


class DailyLimitTest(unittest.TestCase):
    def test_grows_with_the_log_of_days_away(self):
        days = (0, 1, 2, 3, 7, 14, 30, 400)
        self.assertEqual([pacing.daily_limit(d) for d in days], [12, 12, 20, 25, 35, 44, 53, 60])

    def test_never_approved_gets_the_cap(self):
        self.assertEqual(pacing.daily_limit(None), 60)

    def test_settings(self):
        self.assertEqual(pacing.daily_limit(1, 5, 30), 5)
        self.assertEqual(pacing.daily_limit(30, 5, 15), 15)
        self.assertEqual(pacing.daily_limit(3, 0, 60), 0)


class DaysSinceTest(unittest.TestCase):
    def days(self, last_approved_days_ago):
        calls = []

        def approved_within(n):  # like Anki's introduced:n, with today as day 1
            calls.append(n)
            return last_approved_days_ago is not None and n > last_approved_days_ago

        return pacing.days_since_last_approval(approved_within), calls

    def test_finds_the_most_recent_day_in_a_few_queries(self):
        for ago in (0, 1, 2, 6, 13, 200, 364):
            result, calls = self.days(ago)
            self.assertEqual(result, ago)
            self.assertLessEqual(len(calls), 10)

    def test_none_when_nothing_approved_this_year(self):
        self.assertIsNone(self.days(None)[0])
        self.assertIsNone(self.days(400)[0])


class TodayTest(unittest.TestCase):
    def test_worked_out_once_a_day(self):
        limit, state = pacing.limit_for_today(100, (12, 60), {}, lambda: 25)
        self.assertEqual(limit, 25)
        # Later the same day, after approving some, the allowance doesn't shrink.
        self.assertEqual(pacing.limit_for_today(100, (12, 60), state, lambda: 12), (25, state))
        self.assertEqual(pacing.limit_for_today(101, (12, 60), state, lambda: 12)[0], 12)  # the next day
        self.assertEqual(pacing.limit_for_today(100, (8, 60), state, lambda: 8)[0], 8)  # settings changed


class FakeDecks:
    def __init__(self, preset):
        self.config = {"name": preset, "new": {"perDay": 100}}
        self.updates = []

    def by_name(self, name):
        return {"id": 5} if name == "Claude::Inbox" else None

    def config_dict_for_deck_id(self, deck_id):
        return copy.deepcopy(self.config)

    def update_config(self, config):
        self.config = config
        self.updates.append(config["new"]["perDay"])


class FakeCollection:
    def __init__(self, days_ago, preset="Claude Inbox"):
        self.decks = FakeDecks(preset)
        self.sched = types.SimpleNamespace(today=200)
        self.days_ago = days_ago

    def find_cards(self, query):
        n = int(query.rsplit(":", 1)[1])
        return [1] if self.days_ago is not None and n > self.days_ago else []


class AddonGlueTest(unittest.TestCase):
    """Load the real add-on package with a stand-in `aqt`, as Anki would."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        shutil.copytree(ADDON, self.dir / "claude_inbox_pacing")
        self.hooks = types.SimpleNamespace(profile_did_open=[], state_will_change=[])
        self.mw = types.SimpleNamespace(col=None, addonManager=types.SimpleNamespace(
            getConfig=lambda name: {"new_cards_on_a_normal_day": 12, "most_new_cards_in_a_day": 60}))
        modules = {"aqt": types.SimpleNamespace(gui_hooks=self.hooks, mw=self.mw)}
        patcher = mock.patch.dict(sys.modules, modules)
        patcher.start()
        self.addCleanup(patcher.stop)
        spec = importlib.util.spec_from_file_location(
            "claude_inbox_pacing", self.dir / "claude_inbox_pacing" / "__init__.py",
            submodule_search_locations=[str(self.dir / "claude_inbox_pacing")])
        self.addon = importlib.util.module_from_spec(spec)
        sys.modules["claude_inbox_pacing"] = self.addon
        self.addCleanup(sys.modules.pop, "claude_inbox_pacing.pacing", None)
        spec.loader.exec_module(self.addon)

    def test_registers_its_hooks(self):
        self.assertEqual(self.hooks.profile_did_open, [self.addon.apply_limit])
        self.assertEqual(len(self.hooks.state_will_change), 1)

    def test_sets_the_inbox_limit_and_keeps_it_for_the_day(self):
        self.mw.col = FakeCollection(days_ago=3)
        self.addon.apply_limit()
        self.assertEqual(self.mw.col.decks.config["new"]["perDay"], 25)
        state = json.loads((self.dir / "claude_inbox_pacing" / "user_files" / "today.json").read_text())
        self.assertEqual((state["day"], state["limit"]), (200, 25))

        self.mw.col.days_ago = 0  # approved some today, then back to the deck list
        self.hooks.state_will_change[0]("deckBrowser", "review")
        self.assertEqual(self.mw.col.decks.updates, [25])

    def test_leaves_other_presets_alone(self):
        self.mw.col = FakeCollection(days_ago=3, preset="Default")
        self.addon.apply_limit()
        self.assertEqual(self.mw.col.decks.config["new"]["perDay"], 100)

    def test_errors_never_reach_anki(self):
        self.mw.col = FakeCollection(days_ago=3)
        self.mw.col.find_cards = mock.Mock(side_effect=RuntimeError("boom"))
        with mock.patch("builtins.print") as printed:
            self.addon.apply_limit()
        self.assertIn("boom", printed.call_args[0][0])

    def test_nothing_happens_without_a_collection(self):
        self.mw.col = None
        self.addon.apply_limit()


if __name__ == "__main__":
    unittest.main()
