import datetime as dt
import unittest

from anki_inbox.cards import CardError, build_note, clean_svg, format_text, normalize

SVG = '<svg width="200" height="100"><rect x="10" y="10" width="50" height="30"/><text x="80" y="40">A</text></svg>'


class FormatTextTest(unittest.TestCase):
    def test_escapes_html(self):
        self.assertEqual(format_text("a < b & <script>x</script>"), "a &lt; b &amp; &lt;script&gt;x&lt;/script&gt;")

    def test_markdown_and_simple_tags(self):
        self.assertEqual(format_text("**bold**, *it* and <i>tag</i>"), "<b>bold</b>, <i>it</i> and <i>tag</i>")
        self.assertEqual(format_text("line one\nline two"), "line one<br>line two")

    def test_code_is_left_alone(self):
        self.assertEqual(format_text("`f(**kwargs)` and `$HOME/$USER`"), "<code>f(**kwargs)</code> and <code>$HOME/$USER</code>")
        self.assertEqual(format_text("`a < b`"), "<code>a &lt; b</code>")

    def test_maths(self):
        self.assertEqual(format_text("costs $O(n \\log n)$ time"), "costs \\(O(n \\log n)\\) time")
        self.assertEqual(format_text("$$a*b*c$$"), "\\[a*b*c\\]")
        self.assertEqual(format_text("\\(a<b\\)"), "\\(a&lt;b\\)")
        self.assertEqual(format_text("between $5 and $10"), "between $5 and $10")

    def test_too_long(self):
        with self.assertRaises(CardError):
            format_text("x" * 5000)


class CleanSvgTest(unittest.TestCase):
    def test_adds_namespace_and_viewbox(self):
        svg = clean_svg(SVG)
        self.assertIn('xmlns="http://www.w3.org/2000/svg"', svg)
        self.assertIn('viewBox="0 0 200 100"', svg)

    def test_keeps_existing_viewbox_and_finds_svg_in_fences(self):
        svg = clean_svg('```svg\n<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 5 5"><circle r="2"/></svg>\n```')
        self.assertTrue(svg.startswith("<svg"))
        self.assertEqual(svg.count("viewBox"), 1)

    def test_strips_scripts_and_handlers(self):
        svg = clean_svg('<svg onload="alert(1)"><script>alert(2)</script><rect width="1" height="1"/></svg>')
        self.assertNotIn("script", svg)
        self.assertNotIn("onload", svg)

    def test_rejects_non_svg_and_broken_xml(self):
        with self.assertRaises(CardError):
            clean_svg("<div>not a diagram</div>")
        with self.assertRaises(CardError):
            clean_svg("<svg><rect></svg>")


class BuildNoteTest(unittest.TestCase):
    day = dt.date(2026, 11, 7)

    def test_concept_card(self):
        note = build_note(
            {"kind": "concept", "front": "Why X?", "back": "Because Y", "context": "More", "tags": ["Linear Algebra", "x!"]},
            "Vectors chat",
            self.day,
        )
        self.assertEqual(note.fields["Front"], "Why X?")
        self.assertEqual(note.fields["Source"], "Vectors chat · 7 Nov 2026")
        self.assertEqual(note.tags, ["claude", "claude::concept", "linear_algebra", "x"])
        self.assertEqual(note.media, [])

    def test_app_that_saved_the_card_becomes_a_tag(self):
        card = {"kind": "fact", "front": "Q?", "back": "A"}
        self.assertIn("app::claude-ai", build_note(card, "", self.day, app="claude-ai").tags)
        self.assertIn("app::google_antigravity", build_note(card, "", self.day, app="Google: Antigravity").tags)
        self.assertFalse(any(tag.startswith("app::") for tag in build_note(card, "", self.day).tags))

    def test_visual_card_needs_svg(self):
        with self.assertRaises(CardError):
            build_note({"kind": "visual", "front": "Sketch X", "back": ""}, "", self.day)
        note = build_note({"kind": "visual", "front": "Sketch X", "back": "", "back_svg": SVG}, "", self.day)
        self.assertEqual(len(note.media), 1)
        self.assertEqual(note.fields["Back Image"], f'<img src="{note.media[0].filename}">')
        self.assertEqual(note.fields["Front Image"], "")

    def test_rejects_bad_cards(self):
        for card in ({"kind": "trivia", "front": "a", "back": "b"}, {"kind": "fact", "front": "", "back": "b"}, "not a dict"):
            with self.assertRaises(CardError):
                build_note(card, "", self.day)


class NormalizeTest(unittest.TestCase):
    def test_ignores_case_markup_and_punctuation(self):
        self.assertEqual(normalize("<b>What</b> is TCP's  window?"), normalize("what is tcp s window"))


if __name__ == "__main__":
    unittest.main()
