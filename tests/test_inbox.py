import tempfile
import unittest
from pathlib import Path

from anki_inbox import ankiconnect as anki
from anki_inbox.inbox import DECK, INBOX, MODEL, PRESET, Inbox
from tests.fake_ankiconnect import FakeAnki

SVG = '<svg viewBox="0 0 10 10"><circle cx="5" cy="5" r="4"/></svg>'


def card(front, back="An answer", kind="concept", **extra):
    return dict(kind=kind, front=front, back=back, **extra)


class InboxTest(unittest.TestCase):
    def setUp(self):
        self.fake = FakeAnki()
        anki.URL = self.fake.url
        self.state = Path(tempfile.mkdtemp())
        self.inbox = Inbox(self.state, launch=False)

    def tearDown(self):
        self.fake.close()

    def test_first_save_sets_up_anki(self):
        result = self.inbox.save([card("Why is the sky blue?", "Rayleigh scattering")], "Physics chat")
        self.assertEqual(result["added"], ["Why is the sky blue?"])
        self.assertIn(MODEL, self.fake.models)
        self.assertIn(INBOX, self.fake.decks)
        config = self.fake.configs[self.fake.deck_config[INBOX]]
        self.assertEqual((config["name"], config["new"]["perDay"]), (PRESET, 12))
        fronts = [n["fields"]["Front"] for n in self.fake.notes_in(INBOX)]
        self.assertEqual(len(fronts), 2)  # the welcome card and ours
        self.assertIn("sync", self.fake.calls)

    def test_visual_card_stores_media(self):
        self.inbox.save([card("Sketch a circle", "", kind="visual", back_svg=SVG)], "Geometry")
        [filename] = self.fake.media
        self.assertIn("<circle", self.fake.media[filename])
        note = next(n for n in self.fake.notes.values() if n["fields"]["Front"] == "Sketch a circle")
        self.assertEqual(note["fields"]["Back Image"], f'<img src="{filename}">')
        self.assertIn("claude::visual", note["tags"])

    def test_duplicates_are_skipped(self):
        self.inbox.save([card("What does TCP's congestion window limit?", "Unacknowledged data in flight")], "TCP")
        result = self.inbox.save(
            [
                card("What does TCP’s congestion window limit", "Unacknowledged data in flight"),  # same once normalised
                card("What does the TCP congestion window limit?", "The unacknowledged data in flight"),  # rephrased
                card("What is a TCP RTO?"),
                card("What is a TCP RTO?"),  # duplicate within the batch
            ],
            "TCP",
        )
        self.assertEqual(result["added"], ["What is a TCP RTO?"])
        self.assertEqual(len(result["duplicates"]), 3)

    def test_similar_questions_with_different_answers_are_kept(self):
        result = self.inbox.save(
            [
                card("Why is the sky blue?", "Air scatters short wavelengths more (Rayleigh scattering)"),
                card("Why is the sea blue?", "Water absorbs red light and reflects the sky"),
                card("Sketch the TCP handshake", "", kind="visual", back_svg=SVG),
                card("Sketch the TLS handshake", "", kind="visual", back_svg=SVG),
            ],
            "Colours",
        )
        self.assertEqual(len(result["added"]), 4)

    def test_problems_are_reported_without_blocking_good_cards(self):
        result = self.inbox.save([card("Good card?"), card("", "no front"), card("Sketch", kind="visual")], "Mixed")
        self.assertEqual(result["added"], ["Good card?"])
        self.assertEqual(len(result["problems"]), 2)

    def test_cards_queue_while_anki_is_down_then_deliver(self):
        anki.URL = "http://127.0.0.1:9"  # nothing listens here
        result = self.inbox.save([card("Queued card?")], "Offline chat", app="antigravity")
        self.assertEqual(result["queued"], 1)
        self.assertTrue(self.inbox.has_queue())

        anki.URL = self.fake.url
        result = self.inbox.save([card("Later card?")], "Online chat")
        self.assertEqual(result["added"], ["Later card?"])
        fronts = {n["fields"]["Front"] for n in self.fake.notes_in(INBOX)}
        self.assertIn("Queued card?", fronts)
        self.assertFalse(self.inbox.has_queue())
        queued = next(n for n in self.fake.notes.values() if n["fields"]["Front"] == "Queued card?")
        self.assertTrue(queued["fields"]["Source"].startswith("Offline chat · "))
        self.assertIn("app::antigravity", queued["tags"])  # the app that saved it survives the queue

    def test_tidy_moves_approved_cards_and_counts_waiting(self):
        self.inbox.save([card("First?"), card("Second?")], "Chat")
        self.fake.review("First?")
        result = self.inbox.tidy()
        self.assertEqual(result["moved"], 1)
        self.assertEqual(result["waiting"], 2)  # Second? and the welcome card
        self.assertEqual([n["fields"]["Front"] for n in self.fake.notes_in(DECK)], ["First?"])
        self.assertEqual(self.inbox.read_status()["waiting"], 2)

    def test_find_reports_status(self):
        self.inbox.save([card("What is a monad?", "A monoid in the category of endofunctors"), card("What is a functor?")], "FP")
        self.fake.review("functor")
        self.inbox.tidy()
        matches = self.inbox.find("monad functor")
        self.assertEqual({m["front"]: m["status"] for m in matches}, {"What is a monad?": "waiting in Inbox", "What is a functor?": "approved"})
        self.assertEqual(self.inbox.find("unrelated"), [])

    def test_card_design_changes_reach_anki(self):
        self.inbox.ensure_setup()
        self.fake.models[MODEL]["css"] = "old"
        self.assertEqual(self.inbox.ensure_setup(), ["updated the card styling"])
        self.assertEqual(self.inbox.ensure_setup(), [])


if __name__ == "__main__":
    unittest.main()
