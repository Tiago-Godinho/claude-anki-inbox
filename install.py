#!/usr/bin/env python3
"""Install (or with --uninstall, remove) the Claude → Anki inbox on this Mac.

Installing registers the MCP server with Claude Desktop and, if it's set up, Antigravity;
starts the hourly tidy job; copies the pacing add-on into Anki; and, if Anki is open with
AnkiConnect, creates the note type and decks. It is safe to re-run. Uninstalling leaves your
Anki decks and cards alone.

Claude Desktop keeps its config in memory and writes it back to disk from time to time, so
an edit made while it runs is lost. When Claude is running, the change goes to a one-off
launchd job instead: it waits for Claude to quit, edits the config, and reopens Claude.
"""
from __future__ import annotations

import json
import os
import plistlib
import shutil
import subprocess
import sys
import time
from pathlib import Path

from anki_inbox import ankiconnect as anki
from anki_inbox.inbox import Inbox

ROOT = Path(__file__).resolve().parent
STATE = ROOT / "state"
PYTHON = "/usr/bin/python3"
SERVER_NAME = "anki-inbox"
SERVER = ROOT / "server.py"
WANTED = {"command": PYTHON, "args": [str(SERVER)]}
CLAUDE_CONFIG = Path.home() / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"
CLAUDE_PROCESS = r"^/Applications/Claude\.app/Contents/MacOS/Claude( |$)"
ANTIGRAVITY_CONFIG = Path.home() / ".gemini" / "config" / "mcp_config.json"
ANKI_PROCESS = r"^/Applications/Anki\.app/Contents/MacOS/Anki( |$)"
ANKI_ADDONS = Path.home() / "Library" / "Application Support" / "Anki2" / "addons21"
ADDON_NAME = "claude_inbox_pacing"
ADDON_SOURCE = ROOT / "anki_addon"
ADDON_FILES = ("__init__.py", "pacing.py", "config.json", "config.md")
LAUNCH_AGENTS = Path.home() / "Library" / "LaunchAgents"
LABEL = "local.claude-anki-inbox.tidy"
PLIST = LAUNCH_AGENTS / f"{LABEL}.plist"
CONFIG_LABEL = "local.claude-anki-inbox.config"
CONFIG_PLIST = LAUNCH_AGENTS / f"{CONFIG_LABEL}.plist"
REOPEN_WITHIN = 30 * 60  # reopen Claude after the quit we asked for, not after a later one


def running(pattern: str) -> bool:
    # -a also matches our own ancestors: when this runs inside Claude Code, Claude is one.
    return subprocess.run(["/usr/bin/pgrep", "-a", "-f", pattern], capture_output=True).returncode == 0


# --- MCP client configs (same {"mcpServers": {...}} shape in Claude Desktop and Antigravity) ---

def read_config(path: Path | None = None) -> dict:
    path = path or CLAUDE_CONFIG
    text = path.read_text() if path.exists() else ""
    return json.loads(text) if text.strip() else {}


def config_is(add: bool, path: Path | None = None) -> bool:
    """Whether a config file already has (add) or lacks (not add) the server."""
    servers = read_config(path).get("mcpServers", {})
    return servers.get(SERVER_NAME) == WANTED if add else SERVER_NAME not in servers


def write_mcp_config(path: Path, add: bool) -> bool:
    """Add or remove the server entry in an MCP config file. Returns whether it changed."""
    if config_is(add, path):
        return False
    config = read_config(path)
    servers = config.get("mcpServers", {})
    if path.exists() and path.stat().st_size:
        shutil.copy2(path, path.with_name(f"{path.name}.bak-{time.strftime('%Y%m%d-%H%M%S')}"))
    if add:
        servers[SERVER_NAME] = WANTED
    else:
        servers.pop(SERVER_NAME, None)
    if servers:
        config["mcpServers"] = servers
    else:
        config.pop("mcpServers", None)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(config, indent=2) + "\n")
    tmp.replace(path)
    return True


def write_claude_config(add: bool) -> bool:
    return write_mcp_config(CLAUDE_CONFIG, add)


def update_claude_config(add: bool):
    action = "added" if add else "removed"
    if not running(CLAUDE_PROCESS):
        if write_claude_config(add):
            print(f"{action} {SERVER_NAME} in Claude Desktop's config (takes effect when Claude starts)")
        else:
            print(f"Claude Desktop config already {'has' if add else 'lacks'} {SERVER_NAME}")
        return
    # Claude starts its MCP servers at launch, so a running server means the running app has the entry.
    if running(str(SERVER)) == add and config_is(add):
        print(f"Claude Desktop already {'runs' if add else 'lacks'} {SERVER_NAME}")
        return
    schedule_config_change(add)
    print(f"Claude Desktop is running and would overwrite its config, so {SERVER_NAME} will be {action} "
          "when Claude quits. Quit Claude (⌘Q) and it reopens by itself with the change.")


def update_antigravity_config(add: bool):
    """Antigravity reads ~/.gemini/config/mcp_config.json. Skipped when Antigravity isn't set up."""
    if not ANTIGRAVITY_CONFIG.parent.exists():
        return
    try:
        changed = write_mcp_config(ANTIGRAVITY_CONFIG, add)
    except ValueError as e:
        print(f"couldn't read Antigravity's MCP config ({e}); add {SERVER_NAME} there by hand")
        return
    if changed:
        print(f"{'added' if add else 'removed'} {SERVER_NAME} in Antigravity's MCP config")
    else:
        print(f"Antigravity's MCP config already {'has' if add else 'lacks'} {SERVER_NAME}")


def schedule_config_change(add: bool):
    STATE.mkdir(exist_ok=True)
    load_agent(CONFIG_LABEL, CONFIG_PLIST, {
        "Label": CONFIG_LABEL,
        "ProgramArguments": [PYTHON, str(ROOT / "install.py"), "--config-after-quit",
                             "add" if add else "remove", str(int(time.time()))],
        "RunAtLoad": True,  # also at the next login, until it has done its job
        "ProcessType": "Background",
        "StandardOutPath": str(STATE / "install.log"),
        "StandardErrorPath": str(STATE / "install.log"),
    })


def config_after_quit(add: bool, scheduled_at: float):
    """Run by the one-off launchd job: wait for Claude to quit, then edit its config."""
    while running(CLAUDE_PROCESS):
        time.sleep(1)
    changed = write_claude_config(add)
    print(time.strftime("%Y-%m-%d %H:%M:%S"), f"Claude is closed; config {'updated' if changed else 'already right'}",
          flush=True)
    if time.time() - scheduled_at < REOPEN_WITHIN:
        time.sleep(2)
        subprocess.run(["/usr/bin/open", "-a", "/Applications/Claude.app"])
        print(time.strftime("%Y-%m-%d %H:%M:%S"), "reopened Claude", flush=True)
    CONFIG_PLIST.unlink(missing_ok=True)
    launchctl("bootout", f"gui/{os.getuid()}/{CONFIG_LABEL}")  # this ends the job, so it goes last


# --- the Anki add-on that paces new cards ---

def install_addon() -> bool:
    """Copy the pacing add-on into Anki's add-ons folder. Anki loads add-ons when it starts."""
    if not ANKI_ADDONS.parent.exists():
        print("Anki's data folder isn't there, so the pacing add-on was skipped")
        return False
    target = ANKI_ADDONS / ADDON_NAME
    (target / "user_files").mkdir(parents=True, exist_ok=True)
    changed = False
    for name in ADDON_FILES:
        source, dest = ADDON_SOURCE / name, target / name
        if not dest.exists() or dest.read_bytes() != source.read_bytes():
            shutil.copyfile(source, dest)
            changed = True
    meta = target / "meta.json"
    if not meta.exists():  # Anki keeps your settings in here, so only create it
        meta.write_text(json.dumps({"name": "Claude Inbox pacing"}))
        changed = True
    if not changed:
        print("the Claude Inbox pacing add-on is up to date")
    elif running(ANKI_PROCESS):
        print("installed the Claude Inbox pacing add-on; it starts working when Anki restarts")
    else:
        print("installed the Claude Inbox pacing add-on")
    return changed


def remove_addon():
    target = ANKI_ADDONS / ADDON_NAME
    if target.exists():
        shutil.rmtree(target)
        print("removed the Claude Inbox pacing add-on")


# --- launchd ---

def launchctl(*args) -> subprocess.CompletedProcess:
    return subprocess.run(["/bin/launchctl", *args], capture_output=True, text=True)


def load_agent(label: str, path: Path, plist: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as f:
        plistlib.dump(plist, f)
    domain = f"gui/{os.getuid()}"
    launchctl("bootout", f"{domain}/{label}")  # fine if it wasn't loaded
    result = launchctl("bootstrap", domain, str(path))
    if result.returncode != 0:
        sys.exit(f"launchctl bootstrap {label} failed: {result.stderr.strip()}")


def unload_agent(label: str, path: Path):
    launchctl("bootout", f"gui/{os.getuid()}/{label}")
    path.unlink(missing_ok=True)


def install_job():
    STATE.mkdir(exist_ok=True)
    load_agent(LABEL, PLIST, {
        "Label": LABEL,
        "ProgramArguments": [PYTHON, str(ROOT / "tidy.py")],
        "StartInterval": 3600,
        "RunAtLoad": True,
        "ProcessType": "Background",
        "StandardOutPath": str(STATE / "tidy.out.log"),
        "StandardErrorPath": str(STATE / "tidy.out.log"),
    })
    print(f"installed the hourly tidy job ({PLIST.name})")


def setup_anki():
    if not anki.is_up():
        print("Anki isn't answering (is it open, with AnkiConnect installed?). The note type and decks "
              "will be created the first time a card is saved.")
        return
    changes = Inbox(STATE).ensure_setup()
    print("Anki: " + ("; ".join(changes) if changes else "already set up"))


def main():
    args = sys.argv[1:]
    if args[:1] == ["--config-after-quit"]:
        config_after_quit(args[1] == "add", float(args[2]))
        return
    if "--uninstall" in args:
        unload_agent(CONFIG_LABEL, CONFIG_PLIST)
        update_claude_config(add=False)
        update_antigravity_config(add=False)
        unload_agent(LABEL, PLIST)
        remove_addon()
        print("removed the hourly tidy job. Your Claude decks and cards in Anki were left as they are.")
        return
    update_claude_config(add=True)
    update_antigravity_config(add=True)
    install_job()
    install_addon()
    setup_anki()


if __name__ == "__main__":
    main()
