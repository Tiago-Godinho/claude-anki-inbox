import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.fake_ankiconnect import FakeAnki

ROOT = Path(__file__).resolve().parent.parent


class ServerTest(unittest.TestCase):
    """Drive server.py over stdio the way Claude Desktop does."""

    def setUp(self):
        self.fake = FakeAnki()
        env = dict(os.environ, ANKI_INBOX_URL=self.fake.url, ANKI_INBOX_STATE=tempfile.mkdtemp(), ANKI_INBOX_NO_LAUNCH="1")
        self.proc = subprocess.Popen(
            [sys.executable, str(ROOT / "server.py")],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            env=env,
            text=True,
            encoding="utf-8",
        )

    def tearDown(self):
        self.proc.stdin.close()
        self.proc.wait(timeout=5)
        self.proc.stdout.close()
        self.fake.close()

    def send(self, message):
        self.proc.stdin.write(json.dumps(message) + "\n")
        self.proc.stdin.flush()

    def request(self, request_id, method, params=None):
        self.send({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params or {}})
        reply = json.loads(self.proc.stdout.readline())
        self.assertEqual(reply["id"], request_id)
        return reply

    def test_session(self):
        init = self.request(1, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test", "version": "0"}})
        self.assertEqual(init["result"]["protocolVersion"], "2025-06-18")
        self.assertIn("tools", init["result"]["capabilities"])
        self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})  # no reply expected

        tools = self.request(2, "tools/list")["result"]["tools"]
        self.assertEqual([t["name"] for t in tools], ["save_cards", "find_cards"])

        saved = self.request(3, "tools/call", {
            "name": "save_cards",
            "arguments": {"source": "Unicode chat", "cards": [{"kind": "fact", "front": "What does UTF-8 stand for? ✓", "back": "Unicode Transformation Format, 8-bit"}]},
        })["result"]
        self.assertFalse(saved["isError"])
        self.assertIn("Saved 1 card", saved["content"][0]["text"])
        note = next(n for n in self.fake.notes.values() if n["fields"]["Front"].startswith("What does UTF-8"))
        self.assertIn("app::test", note["tags"])  # the app's name, from clientInfo

        found = self.request(4, "tools/call", {"name": "find_cards", "arguments": {"query": "utf-8"}})["result"]
        self.assertIn("[waiting in Inbox] What does UTF-8 stand for? ✓", found["content"][0]["text"])

        self.assertEqual(self.request(5, "ping")["result"], {})
        self.assertEqual(self.request(6, "resources/list")["error"]["code"], -32601)
        bad = self.request(7, "tools/call", {"name": "save_cards", "arguments": {"cards": "not json"}})["result"]
        self.assertTrue(bad["isError"])


if __name__ == "__main__":
    unittest.main()
