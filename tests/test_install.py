import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import install

ORIGINAL = {"coworkUserFilesPath": "/somewhere", "preferences": {"menuBarEnabled": False}}


class ClaudeConfigTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.config = self.dir / "claude_desktop_config.json"
        self.config.write_text(json.dumps(ORIGINAL))
        patcher = mock.patch.object(install, "CLAUDE_CONFIG", self.config)
        patcher.start()
        self.addCleanup(patcher.stop)

    def read(self):
        return json.loads(self.config.read_text())

    def test_add_keeps_other_settings_and_backs_up(self):
        self.assertTrue(install.write_claude_config(add=True))
        config = self.read()
        self.assertEqual(config["mcpServers"]["anki-inbox"], install.WANTED)
        self.assertEqual(config["preferences"], ORIGINAL["preferences"])
        self.assertEqual(config["coworkUserFilesPath"], ORIGINAL["coworkUserFilesPath"])
        backups = list(self.dir.glob("claude_desktop_config.json.bak-*"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(json.loads(backups[0].read_text()), ORIGINAL)
        self.assertFalse(install.write_claude_config(add=True))  # already there: no change

    def test_remove_restores_the_original_shape(self):
        install.write_claude_config(add=True)
        self.assertTrue(install.write_claude_config(add=False))
        self.assertEqual(self.read(), ORIGINAL)
        self.assertFalse(install.write_claude_config(add=False))

    def test_other_servers_are_left_alone(self):
        self.config.write_text(json.dumps({**ORIGINAL, "mcpServers": {"other": {"command": "x"}}}))
        install.write_claude_config(add=True)
        install.write_claude_config(add=False)
        self.assertEqual(self.read()["mcpServers"], {"other": {"command": "x"}})

    def test_stale_entry_is_replaced_and_removable(self):
        stale = {"command": "/usr/bin/python3", "args": ["/old/place/server.py"]}
        self.config.write_text(json.dumps({"mcpServers": {"anki-inbox": stale}}))
        self.assertFalse(install.config_is(add=True))
        self.assertTrue(install.write_claude_config(add=True))
        self.assertEqual(self.read()["mcpServers"]["anki-inbox"], install.WANTED)
        self.config.write_text(json.dumps({"mcpServers": {"anki-inbox": stale}}))
        self.assertTrue(install.write_claude_config(add=False))
        self.assertEqual(self.read(), {})

    def test_missing_config_is_created(self):
        self.config.unlink()
        self.assertTrue(install.write_claude_config(add=True))
        self.assertEqual(self.read(), {"mcpServers": {"anki-inbox": install.WANTED}})


class AntigravityConfigTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.config = self.dir / "mcp_config.json"
        self.config.write_text("")  # Antigravity starts with an empty file
        for patcher in (mock.patch.object(install, "ANTIGRAVITY_CONFIG", self.config), mock.patch("builtins.print")):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_empty_file_gets_the_server_and_can_lose_it_again(self):
        install.update_antigravity_config(add=True)
        self.assertEqual(json.loads(self.config.read_text()), {"mcpServers": {"anki-inbox": install.WANTED}})
        self.assertEqual(list(self.dir.glob("*.bak-*")), [])  # nothing worth backing up in an empty file
        install.update_antigravity_config(add=False)
        self.assertEqual(json.loads(self.config.read_text()), {})

    def test_skipped_when_antigravity_isnt_set_up(self):
        with mock.patch.object(install, "ANTIGRAVITY_CONFIG", self.dir / "missing" / "mcp_config.json"):
            install.update_antigravity_config(add=True)
        self.assertFalse((self.dir / "missing").exists())

    def test_unreadable_config_is_left_alone(self):
        self.config.write_text("{ // a comment\n}")
        install.update_antigravity_config(add=True)
        self.assertEqual(self.config.read_text(), "{ // a comment\n}")


class AddonInstallTest(unittest.TestCase):
    def setUp(self):
        self.anki2 = Path(tempfile.mkdtemp())
        self.target = self.anki2 / "addons21" / "claude_inbox_pacing"
        for patcher in (
            mock.patch.object(install, "ANKI_ADDONS", self.anki2 / "addons21"),
            mock.patch.object(install, "running", lambda pattern: False),
            mock.patch("builtins.print"),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_copies_once_and_keeps_your_settings(self):
        self.assertTrue(install.install_addon())
        for name in install.ADDON_FILES:
            self.assertEqual((self.target / name).read_bytes(), (install.ADDON_SOURCE / name).read_bytes())
        self.assertEqual(json.loads((self.target / "meta.json").read_text())["name"], "Claude Inbox pacing")

        (self.target / "user_files" / "today.json").write_text("{}")
        (self.target / "meta.json").write_text('{"name": "Claude Inbox pacing", "config": {"new_cards_on_a_normal_day": 8}}')
        self.assertFalse(install.install_addon())
        self.assertTrue((self.target / "user_files" / "today.json").exists())
        self.assertIn('"config"', (self.target / "meta.json").read_text())

        install.remove_addon()
        self.assertFalse(self.target.exists())

    def test_skipped_without_anki(self):
        with mock.patch.object(install, "ANKI_ADDONS", self.anki2 / "no-anki" / "addons21"):
            self.assertFalse(install.install_addon())
        self.assertFalse((self.anki2 / "no-anki").exists())


class AfterQuitTest(unittest.TestCase):
    """The one-off job that edits the config once Claude has quit."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.config = self.dir / "claude_desktop_config.json"
        self.config.write_text(json.dumps(ORIGINAL))
        self.plist = self.dir / "agent.plist"
        self.plist.write_text("placeholder")
        self.opened = []
        self.launchctl = []
        self.still_running = [True, True, False]  # Claude takes two checks to quit
        for patcher in (
            mock.patch.object(install, "CLAUDE_CONFIG", self.config),
            mock.patch.object(install, "CONFIG_PLIST", self.plist),
            mock.patch.object(install, "running", lambda pattern: self.still_running.pop(0)),
            mock.patch.object(install.subprocess, "run", lambda cmd, **kw: self.opened.append(cmd)),
            mock.patch.object(install, "launchctl", lambda *args: self.launchctl.append(args)),
            mock.patch.object(install.time, "sleep", lambda seconds: None),
            mock.patch("builtins.print"),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_waits_for_the_quit_then_edits_reopens_and_removes_itself(self):
        install.config_after_quit(add=True, scheduled_at=time.time())
        self.assertEqual(self.still_running, [])
        self.assertEqual(json.loads(self.config.read_text())["mcpServers"]["anki-inbox"], install.WANTED)
        self.assertEqual(self.opened, [["/usr/bin/open", "-a", "/Applications/Claude.app"]])
        self.assertFalse(self.plist.exists())
        self.assertEqual(self.launchctl[-1][0], "bootout")

    def test_a_much_later_quit_does_not_reopen_claude(self):
        install.config_after_quit(add=True, scheduled_at=time.time() - 2 * 3600)
        self.assertIn("mcpServers", json.loads(self.config.read_text()))
        self.assertEqual(self.opened, [])


if __name__ == "__main__":
    unittest.main()
