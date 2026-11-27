"""tidy.report: the optional hourly POST of the waiting count, against a local receiver."""
import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

import tidy
from anki_inbox.inbox import Inbox


class Receiver(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.received.append((self.headers.get("Authorization"), body))
        self.send_response(self.server.reply)
        self.end_headers()

    def log_message(self, *args):
        pass


class ReportTest(unittest.TestCase):
    def setUp(self):
        server = HTTPServer(("127.0.0.1", 0), Receiver)
        server.received, server.reply = [], 204
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.server = server
        self.url = f"http://127.0.0.1:{server.server_port}/anki-inbox"
        self.state = Path(tempfile.mkdtemp())
        patcher = mock.patch.object(tidy, "STATE", self.state)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.inbox = Inbox(self.state, launch=False)

    def configure(self, **config):
        (self.state / "report.json").write_text(json.dumps(config))

    def test_nothing_is_sent_without_report_json(self):
        tidy.report(self.inbox, 3)
        self.assertEqual(self.server.received, [])

    def test_sends_the_count_with_the_token(self):
        self.configure(url=self.url, token="secret")
        self.inbox.write_status(counted_at=1000)
        tidy.report(self.inbox, 3)
        self.assertEqual(self.server.received, [("Bearer secret", {"waiting": 3, "counted_at": 1000})])
        self.assertEqual(self.inbox.read_status()["reported_waiting"], 3)

    def test_resends_only_when_the_count_changes_or_goes_stale(self):
        self.configure(url=self.url)  # no token, so no Authorization header
        tidy.report(self.inbox, 3)
        tidy.report(self.inbox, 3)
        self.assertEqual(len(self.server.received), 1)
        tidy.report(self.inbox, 4)
        self.assertEqual(len(self.server.received), 2)
        self.inbox.write_status(reported_at=0)  # sent long ago
        tidy.report(self.inbox, 4)
        self.assertEqual(len(self.server.received), 3)
        self.assertEqual({auth for auth, _ in self.server.received}, {None})

    def test_problems_are_logged_not_raised(self):
        with self.assertLogs("anki_inbox", "WARNING") as logs:
            self.configure(token="but no url")
            tidy.report(self.inbox, 3)
            (self.state / "report.json").write_text("{not json")
            tidy.report(self.inbox, 3)
            self.configure(url=self.url)
            self.server.reply = 500
            tidy.report(self.inbox, 3)
        self.assertEqual(len(logs.records), 3)
        self.assertEqual(len(self.server.received), 1)
        self.assertNotIn("reported_waiting", self.inbox.read_status())  # so the next run tries again


if __name__ == "__main__":
    unittest.main()
