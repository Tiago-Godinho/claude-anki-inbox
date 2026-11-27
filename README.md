# Claude → Anki inbox

Turn what you learn in AI chats into Anki flashcards without writing them. While you chat,
Claude (or Google's Antigravity) saves cards on its own whenever something gets cleared up:
a concept, a fact worth knowing in a year, or a diagram worth seeing again. The cards wait in
an Anki deck called **Claude::Inbox**, and you approve each one the first time you see it, so
approving a card is also its first review.

An unofficial community project, not affiliated with Anthropic or Google.

```
chat in Claude Desktop ──save_cards──▶ server.py ──AnkiConnect──▶ Anki: Claude::Inbox
  or Antigravity                                                       │ first review = approval
                                                                       ▼
hourly tidy.py ─────────── moves approved cards ───────────────────▶ Anki: Claude
```

## What you need

- A Mac. Everything runs on your own machine.
- [Anki](https://apps.ankiweb.net) with the [AnkiConnect](https://ankiweb.net/shared/info/2055492159)
  add-on.
- Claude Desktop, Antigravity, or both. Other apps that run MCP servers work too
  ([see below](#other-mcp-apps)).
- Python 3.9 or newer at `/usr/bin/python3`. If macOS offers to install the command line
  developer tools the first time you run it, accept. There is nothing else to install.

Tested on macOS 26 with Anki 26.8, Claude Desktop and Antigravity 2.35.

## Install

1. In Anki, choose **Tools → Add-ons → Get Add-ons…**, enter `2055492159` (AnkiConnect) and
   restart Anki.
2. Download this project and run the installer:

   ```bash
   git clone https://github.com/Tiago-Godinho/claude-anki-inbox.git
   cd claude-anki-inbox
   /usr/bin/python3 install.py
   ```

   The installer registers the card tool with Claude Desktop and Antigravity, starts an hourly
   background job, and copies a small add-on into Anki that paces new cards. If Anki is open,
   it also creates the decks, with a welcome card. It's safe to run again. Leave the folder
   where it is afterwards: the apps run the code from there.
3. Restart the apps so they pick everything up. If Claude Desktop was open, just quit it (⌘Q):
   it reopens by itself with the change. Quit and reopen Antigravity and Anki yourself.
4. Recommended: ask Claude to save cards without being asked. In Claude, open
   **Settings → Profile** and add this to your personal preferences:

   > When the save_cards tool is available and a conversation clears up a concept for me,
   > surfaces a durable fact worth knowing in a year, or produces a diagram worth seeing again,
   > save flashcards with it on your own, without asking. Don't mention the cards in your reply.

   For Antigravity, put the same text in `~/.gemini/GEMINI.md`.

### Other MCP apps

The card tool is an ordinary MCP server, so any app that runs local MCP servers can use it:
point it at `/usr/bin/python3 /path/to/claude-anki-inbox/server.py`. For Claude Code, run this
from the project folder:

```bash
claude mcp add --scope user anki-inbox -- /usr/bin/python3 "$PWD/server.py"
```

## Approving cards

Open Anki and study **Claude::Inbox**. Each card is a first flash:

- **Approve:** answer it as usual (Again, Hard, Good or Easy).
- **Fix:** press **E** to edit it, then answer it.
- **Reject:** choose **More → Delete Note**.

Approved cards move to the **Claude** deck within the hour.

## How many new cards a day

The **Claude Inbox pacing** add-on sets how many new cards the Inbox shows each day. The
number grows with the log of the days since you last approved a card, so coming back after a
break shows a few more cards rather than a pile of them:

| Days since you last approved cards | 1 | 2 | 3 | 7 | 14 | 30 |
| --- | --- | --- | --- | --- | --- | --- |
| New cards shown | 12 | 20 | 25 | 35 | 44 | 53 |

It never shows more than 60. Change the numbers in Anki under **Tools → Add-ons → Claude Inbox
pacing → Config**. For more cards on a particular day, use **Custom Study → Increase today's
new card limit**. Cards beyond the limit just wait their turn.

## What gets saved

The rules the apps follow are in the `save_cards` tool description in
[anki_inbox/tools.py](anki_inbox/tools.py). In short: concepts that got cleared up, durable
facts and diagrams worth seeing again, at most 3 cards per topic. Never circumstantial
know-how (visa rules, a company's fees or terms, shopping advice), details of the task at hand
or personal information. Near-duplicates of cards you already have are skipped. Each card is
tagged with the app that saved it, such as `app::claude-ai`.

The apps read the rules when they start the tool, so restart them after changing the rules.
The card design is in [anki_inbox/templates/](anki_inbox/templates/).

If Anki is closed when a card is saved, the tool opens it in the background. If that fails,
the cards wait in `state/queue.jsonl` and go in by themselves later.

## Optional: send the waiting count somewhere

To show the number of waiting cards in a morning brief or a phone notification, create
`state/report.json`:

```json
{"url": "https://example.com/anki-inbox", "token": "a-long-random-string"}
```

The hourly job then POSTs `{"waiting": 7, "counted_at": 1764000000}` to that URL, with an
`Authorization: Bearer` header when there's a token. It sends whenever the count changes, and
at least every 6 hours so the receiver can tell the number is fresh. `counted_at` is a Unix
timestamp.

## Privacy

Cards go straight from the app to Anki on your Mac. Nothing in this project sends data
anywhere else, apart from the optional report above. Your chats themselves are handled by
Claude or Antigravity as usual.

## If no cards appear

- Check that Anki has AnkiConnect, and that you restarted the apps after installing.
- In Claude Desktop, **Settings → Developer** should list `anki-inbox` as running.
- The tool logs to `state/server.log` and the hourly job to `state/tidy.log`.

## Uninstall

```bash
/usr/bin/python3 install.py --uninstall
```

This removes the tool from the apps, the hourly job and the add-on. Your decks and cards stay
in Anki.

## How it's built

| File | What it does |
| --- | --- |
| `server.py` | The MCP server the apps start, with the tools `save_cards` and `find_cards`. |
| `anki_inbox/` | The AnkiConnect client, card formatting and SVG clean-up, the Inbox logic and the tool descriptions. |
| `anki_addon/` | The Claude Inbox pacing add-on, copied into Anki as `addons21/claude_inbox_pacing`. |
| `tidy.py` | The hourly launchd job (`local.claude-anki-inbox.tidy`): delivers queued cards, moves approved ones and sends the optional report. |
| `install.py` | Installs and removes all of the above. |
| `state/` | Runtime files: the queue, `status.json`, logs and the optional `report.json`. |

Everything uses only the Python standard library. To run the tests, which use a fake
AnkiConnect:

```bash
/usr/bin/python3 -m unittest discover -s tests -t .
```

Claude Desktop rewrites its config from memory while it runs, so an edit made then is lost.
When Claude is open, `install.py` leaves a one-off launchd job (`local.claude-anki-inbox.config`)
that makes the change once you quit Claude, then reopens it. Its log is `state/install.log`.

## License

[MIT](LICENSE)
